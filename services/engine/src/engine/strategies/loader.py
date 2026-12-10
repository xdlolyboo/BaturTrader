"""Dynamic strategy factory loader (`ENGINE_STRATEGY_MODULE`)."""

from __future__ import annotations

import importlib
from collections.abc import Callable

from engine.strategies.base import BaseStrategy

DEFAULT_STRATEGY_MODULE = "engine.strategies.symbolic_stub:build_symbolic_strategies"


def load_strategy_factory(
    spec: str = DEFAULT_STRATEGY_MODULE,
) -> Callable[[], list[BaseStrategy]]:
    """Dynamically resolve '<module_path>:<factory_fn>' so private alpha strategies
    can be plugged in at deploy time without existing in the public repository.
    """
    module_path, sep, attr_name = spec.partition(":")
    if not sep or not module_path or not attr_name:
        raise ValueError(
            f"Invalid ENGINE_STRATEGY_MODULE format: {spec!r} (expected 'module:callable')"
        )
    mod = importlib.import_module(module_path)
    factory = getattr(mod, attr_name)
    if not callable(factory):
        raise TypeError(f"{spec!r} is not callable")
    return factory
