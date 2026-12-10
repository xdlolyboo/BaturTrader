"""Redis Streams bus helpers (XADD MAXLEN ~, XGROUP CREATE, XREADGROUP, XAUTOCLAIM)."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, overload

from pydantic import BaseModel
from redis.asyncio import Redis
from redis.asyncio import from_url as redis_from_url
from redis.exceptions import ResponseError

from common.contracts import ContractModel, StreamEnvelope

STREAM_MAXLEN: MappingProxyType[str, int] = MappingProxyType(
    {
        "market.bars": 25000,
        "orders.reports": 25000,
        "signals.generated": 10000,
        "signals.trade": 10000,
        "orders.requests.alpaca_paper": 10000,
        "orders.requests.binance_testnet": 10000,
        "orders.requests.bybit_testnet": 10000,
        "orders.requests.okx_demo": 10000,
        "control.emergency": 10000,
        "notifications.outbound": 5000,
        "sentiment.scores": 5000,
    }
)


def get_stream_maxlen(stream: str) -> int | None:
    """Return bounded approximate MAXLEN for a canonical stream name."""
    if stream in STREAM_MAXLEN:
        return STREAM_MAXLEN[stream]
    if stream.startswith("orders.requests."):
        return 10000
    return None


def create_redis_client(
    url: str,
    *,
    decode_responses: bool = True,
    max_connections: int = 10,
    **kwargs: Any,
) -> Redis:
    """Create an async Redis client/pool with bounded connections."""
    return redis_from_url(
        url,
        decode_responses=decode_responses,
        max_connections=max_connections,
        **kwargs,
    )


create_redis_pool = create_redis_client


async def ensure_consumer_group(
    redis: Redis,
    stream: str,
    group: str,
    start_id: str = "0",
) -> None:
    """Idempotently create a Redis Stream consumer group (MKSTREAM)."""
    try:
        await redis.xgroup_create(
            name=stream,
            groupname=group,
            id=start_id,
            mkstream=True,
        )
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def _decode_str(val: str | bytes) -> str:
    if isinstance(val, bytes):
        return val.decode("utf-8")
    return str(val)


def _decode_fields(fields: dict[Any, Any]) -> dict[str, str]:
    return {_decode_str(k): _decode_str(v) for k, v in fields.items()}


def _unwrap_entry[TModel: BaseModel](
    fields: dict[Any, Any], model_cls: type[TModel] | None = None
) -> Any:
    decoded = _decode_fields(fields)
    envelope = StreamEnvelope.model_validate(decoded)
    if model_cls is not None:
        return model_cls.model_validate_json(envelope.payload)
    return envelope.unwrap()


async def publish_envelope(
    redis: Redis,
    stream: str,
    model: ContractModel,
    *,
    event_id: str | None = None,
    maxlen: int | None = None,
) -> str:
    """Wrap a contract model in StreamEnvelope and XADD with approximate MAXLEN ~."""
    envelope = StreamEnvelope.wrap(model)
    if event_id is not None:
        envelope.event_id = event_id
    effective_maxlen = maxlen if maxlen is not None else get_stream_maxlen(stream)
    fields: dict[Any, Any] = envelope.to_redis_fields()
    if effective_maxlen is not None:
        entry_id = await redis.xadd(
            stream,
            fields,
            maxlen=effective_maxlen,
            approximate=True,
        )
    else:
        entry_id = await redis.xadd(stream, fields)
    return _decode_str(entry_id)


@overload
async def read_group_envelopes(
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: None = None,
    *,
    count: int = 20,
    block_ms: int | None = 2000,
    stream_id: str = ">",
) -> list[tuple[str, ContractModel]]: ...


@overload
async def read_group_envelopes[TModel: BaseModel](
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: type[TModel],
    *,
    count: int = 20,
    block_ms: int | None = 2000,
    stream_id: str = ">",
) -> list[tuple[str, TModel]]: ...


async def read_group_envelopes[TModel: BaseModel](
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: type[TModel] | None = None,
    *,
    count: int = 20,
    block_ms: int | None = 2000,
    stream_id: str = ">",
) -> list[tuple[str, Any]]:
    """Read and unwrap StreamEnvelope entries via XREADGROUP."""
    effective_block = block_ms if (block_ms is not None and block_ms > 0) else None
    response = await redis.xreadgroup(
        groupname=group,
        consumername=consumer,
        streams={stream: stream_id},
        count=count,
        block=effective_block,
    )
    if not response:
        return []

    results: list[tuple[str, Any]] = []
    for _stream_name, entries in response:
        for entry_id, fields in entries:
            if not fields:
                continue
            results.append((_decode_str(entry_id), _unwrap_entry(fields, model_cls)))
    return results


@overload
async def xautoclaim_envelopes(
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: None = None,
    *,
    min_idle_time_ms: int = 30000,
    start_id: str = "0-0",
    count: int = 20,
) -> list[tuple[str, ContractModel]]: ...


@overload
async def xautoclaim_envelopes[TModel: BaseModel](
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: type[TModel],
    *,
    min_idle_time_ms: int = 30000,
    start_id: str = "0-0",
    count: int = 20,
) -> list[tuple[str, TModel]]: ...


async def xautoclaim_envelopes[TModel: BaseModel](
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    model_cls: type[TModel] | None = None,
    *,
    min_idle_time_ms: int = 30000,
    start_id: str = "0-0",
    count: int = 20,
) -> list[tuple[str, Any]]:
    """Recover idle pending StreamEnvelope entries via XAUTOCLAIM."""
    raw = await redis.xautoclaim(
        name=stream,
        groupname=group,
        consumername=consumer,
        min_idle_time=min_idle_time_ms,
        start_id=start_id,
        count=count,
    )
    if not raw or len(raw) < 2:
        return []
    entries = raw[1]
    results: list[tuple[str, Any]] = []
    for entry_id, fields in entries:
        if not fields:
            continue
        results.append((_decode_str(entry_id), _unwrap_entry(fields, model_cls)))
    return results


async def ack_envelopes(
    redis: Redis,
    stream: str,
    group: str,
    *entry_ids: str,
) -> int:
    """Acknowledge one or more stream entry IDs via XACK."""
    if not entry_ids:
        return 0
    return int(await redis.xack(stream, group, *entry_ids))
