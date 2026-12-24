"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import * as THREE from "three";
import {
  computeTrendCurvePoints,
  type HeroCalloutPin,
  type HeroCandle,
  type ShowcaseExchangeConfig,
} from "@/lib/showcase-data";

interface IsometricCandleSceneProps {
  exchange: ShowcaseExchangeConfig;
  candles: HeroCandle[];
  callouts: HeroCalloutPin[];
}

interface HoveredCandleInfo {
  index: number;
  isBull: boolean;
  open: number;
  high: number;
  low: number;
  close: number;
}

const CANDLE_SPACING = 0.94;
const CANDLE_WIDTH = 0.59;
const CANDLE_DEPTH = 0.59;
const Y_OFFSET = 0.58;
const Y_SCALE = 0.58;
const BASE_YAW = (-39 * Math.PI) / 180;
const BASE_PITCH = (27 * Math.PI) / 180;
const CAMERA_RADIUS = 28;
const CAMERA_TARGET = new THREE.Vector3(0, 3.05, 0);

const BULL_COLOR = 0x38ba80;
const BULL_HOVER_COLOR = 0x4ad094;
const BEAR_COLOR = 0xe24f57;
const BEAR_HOVER_COLOR = 0xf0686f;

function mapHeight(val: number): number {
  return Y_OFFSET + val * Y_SCALE;
}

function candleX(index: number, count: number): number {
  return (index - (count - 1) / 2) * CANDLE_SPACING;
}

function formatReadoutPrice(value: number): string {
  if (value >= 1000) {
    return value.toLocaleString("en-US", {
      minimumFractionDigits: 1,
      maximumFractionDigits: 1,
    });
  }
  if (value >= 10) {
    return value.toLocaleString("en-US", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }
  return value.toLocaleString("en-US", {
    minimumFractionDigits: 3,
    maximumFractionDigits: 3,
  });
}

/**
 * Chamfered upright rectangular prism (beveled only on XZ corners) so vertical
 * scaling never distorts edge highlights and every candle feels editorial & tactile.
 */
function createChamferedPrismGeometry(
  width: number,
  depth: number,
  chamfer: number = 0.045,
): THREE.ExtrudeGeometry {
  const hw = width / 2;
  const hd = depth / 2;
  const c = Math.min(chamfer, hw * 0.35, hd * 0.35);

  const shape = new THREE.Shape();
  shape.moveTo(-hw + c, -hd);
  shape.lineTo(hw - c, -hd);
  shape.lineTo(hw, -hd + c);
  shape.lineTo(hw, hd - c);
  shape.lineTo(hw - c, hd);
  shape.lineTo(-hw + c, hd);
  shape.lineTo(-hw, hd - c);
  shape.lineTo(-hw, -hd + c);
  shape.closePath();

  const geom = new THREE.ExtrudeGeometry(shape, {
    depth: 1,
    bevelEnabled: false,
    curveSegments: 1,
  });
  // Rotate so extrusion axis (Z: 0..1) becomes vertical Y (-0.5..+0.5)
  geom.rotateX(-Math.PI / 2);
  geom.translate(0, -0.5, 0);
  geom.computeVertexNormals();
  return geom;
}

/**
 * Builds a subtle radial-fading isometric grid on y = 0 that dissolves smoothly
 * into the #11141A charcoal canvas with zero hard border edges.
 */
function createFadingIsometricGrid(): THREE.LineSegments {
  const halfX = 13.5;
  const halfZ = 7.5;
  const step = 1.0;
  const subdivisions = 24;

  const positions: number[] = [];
  const colors: number[] = [];

  const bgColor = new THREE.Color("#11141A");
  const lineColor = new THREE.Color("#49576D");
  const tmpColor = new THREE.Color();

  const pushSegment = (
    x1: number,
    z1: number,
    x2: number,
    z2: number,
  ) => {
    const fade = (x: number, z: number) => {
      const dist = Math.hypot(x / (halfX * 0.94), z / (halfZ * 0.94));
      const t = Math.max(0, Math.min(1, 1 - (dist - 0.14) / 0.86));
      return t * t * (3 - 2 * t);
    };

    const f1 = fade(x1, z1);
    const f2 = fade(x2, z2);
    if (f1 < 0.01 && f2 < 0.01) return;

    positions.push(x1, 0, z1, x2, 0, z2);

    tmpColor.copy(bgColor).lerp(lineColor, f1 * 0.78);
    colors.push(tmpColor.r, tmpColor.g, tmpColor.b);

    tmpColor.copy(bgColor).lerp(lineColor, f2 * 0.78);
    colors.push(tmpColor.r, tmpColor.g, tmpColor.b);
  };

  // Lines parallel to X axis
  for (let z = -halfZ; z <= halfZ; z += step) {
    for (let i = 0; i < subdivisions; i += 1) {
      const x1 = -halfX + (i / subdivisions) * (halfX * 2);
      const x2 = -halfX + ((i + 1) / subdivisions) * (halfX * 2);
      pushSegment(x1, z, x2, z);
    }
  }

  // Lines parallel to Z axis
  for (let x = -halfX; x <= halfX; x += step) {
    for (let i = 0; i < subdivisions; i += 1) {
      const z1 = -halfZ + (i / subdivisions) * (halfZ * 2);
      const z2 = -halfZ + ((i + 1) / subdivisions) * (halfZ * 2);
      pushSegment(x, z1, x, z2);
    }
  }

  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute(
    "position",
    new THREE.Float32BufferAttribute(positions, 3),
  );
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(colors, 3));

  const material = new THREE.LineBasicMaterial({
    vertexColors: true,
    transparent: true,
    opacity: 0.78,
    depthWrite: false,
  });

  return new THREE.LineSegments(geometry, material);
}

/**
 * Generates a soft circular contact shadow texture so candles clearly read
 * as floating cleanly above the isometric grid plane.
 */
function createContactShadowTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const size = 96;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const grad = ctx.createRadialGradient(
    size / 2,
    size / 2,
    size * 0.08,
    size / 2,
    size / 2,
    size * 0.48,
  );
  grad.addColorStop(0, "rgba(4, 6, 10, 0.58)");
  grad.addColorStop(0.55, "rgba(4, 6, 10, 0.24)");
  grad.addColorStop(1, "rgba(4, 6, 10, 0)");

  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);

  const texture = new THREE.CanvasTexture(canvas);
  texture.needsUpdate = true;
  return texture;
}

/**
 * Isometric SVG fallback rendered seamlessly only if WebGL is unavailable.
 */
function IsometricSvgFallback({
  candles,
  callouts,
}: {
  candles: HeroCandle[];
  callouts: HeroCalloutPin[];
}) {
  const width = 920;
  const height = 470;
  const trend = computeTrendCurvePoints(candles);

  const project = (idx: number, val: number) => {
    const t = idx / Math.max(1, candles.length - 1);
    const x = 92 + t * 736;
    const baseY = 392 - t * 138;
    const y = baseY - val * 24;
    return { x, y };
  };

  const trendPath = trend
    .map((val, idx) => {
      const p = project(idx, val);
      return `${idx === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`;
    })
    .join(" ");

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="h-full w-full select-none"
      role="img"
      aria-label="Isometric candlestick chart"
    >
      {/* Subtle isometric grid */}
      <g stroke="rgba(255,255,255,0.06)" strokeWidth="1">
        {Array.from({ length: 11 }).map((_, idx) => {
          const offset = idx * 42;
          return (
            <line
              key={`g1-${idx}`}
              x1={60 + offset * 0.7}
              y1={360 + offset * 0.16}
              x2={420 + offset * 0.7}
              y2={195 + offset * 0.16}
            />
          );
        })}
        {Array.from({ length: 11 }).map((_, idx) => {
          const offset = idx * 42;
          return (
            <line
              key={`g2-${idx}`}
              x1={70 + offset * 0.8}
              y1={340 - offset * 0.34}
              x2={390 + offset * 0.8}
              y2={458 - offset * 0.34}
            />
          );
        })}
      </g>

      {/* Smooth moving average line */}
      <path
        d={trendPath}
        fill="none"
        stroke="#A4AEBC"
        strokeOpacity="0.65"
        strokeWidth="2"
      />

      {/* Isometric prisms */}
      {candles.map((c, idx) => {
        const isBull = c.close >= c.open;
        const topVal = Math.max(c.open, c.close);
        const botVal = Math.min(c.open, c.close);
        const pHigh = project(idx, c.high);
        const pLow = project(idx, c.low);
        const pTop = project(idx, topVal);
        const pBot = project(idx, botVal);
        const fillFront = isBull ? "#34B37B" : "#DF4A52";
        const fillSide = isBull ? "#268C5F" : "#B4373E";
        const fillTop = isBull ? "#4AC58F" : "#EC656C";
        const w = 13;
        const skew = 7;

        return (
          <g key={c.index}>
            <line
              x1={pHigh.x}
              y1={pHigh.y}
              x2={pLow.x}
              y2={pLow.y}
              stroke={fillFront}
              strokeWidth="3"
              strokeLinecap="round"
            />
            <polygon
              points={`${pTop.x - w},${pTop.y} ${pTop.x},${pTop.y + skew} ${pBot.x},${pBot.y + skew} ${pBot.x - w},${pBot.y}`}
              fill={fillFront}
            />
            <polygon
              points={`${pTop.x},${pTop.y + skew} ${pTop.x + w},${pTop.y} ${pBot.x + w},${pBot.y} ${pBot.x},${pBot.y + skew}`}
              fill={fillSide}
            />
            <polygon
              points={`${pTop.x},${pTop.y - skew} ${pTop.x + w},${pTop.y} ${pTop.x},${pTop.y + skew} ${pTop.x - w},${pTop.y}`}
              fill={fillTop}
            />
          </g>
        );
      })}

      {/* Callout tags */}
      {callouts.map((pin) => {
        const candle = candles[pin.candleIndex];
        if (!candle) return null;
        const anchor =
          pin.position === "above"
            ? project(pin.candleIndex, candle.high + 0.35)
            : project(pin.candleIndex, candle.low - 0.35);
        const dir = pin.position === "above" ? -1 : 1;
        const stem = 32;
        const labelY = anchor.y + dir * stem;
        const text = `${pin.agent}: ${pin.actionText}`;
        return (
          <g key={pin.id}>
            <circle cx={anchor.x} cy={anchor.y} r="2.5" fill="#9AA5B4" />
            <line
              x1={anchor.x}
              y1={anchor.y}
              x2={anchor.x}
              y2={labelY}
              stroke="rgba(255,255,255,0.28)"
              strokeWidth="1"
            />
            <rect
              x={anchor.x - 86}
              y={dir < 0 ? labelY - 26 : labelY}
              width="172"
              height="26"
              rx="6"
              fill="#191F28"
              stroke="rgba(255,255,255,0.12)"
            />
            <text
              x={anchor.x}
              y={dir < 0 ? labelY - 9 : labelY + 17}
              textAnchor="middle"
              fill="#E6EDF3"
              fontSize="11.5"
              fontWeight="500"
            >
              {pin.side === "BUY" ? "▲ " : "▼ "}
              {text}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

export function IsometricCandleScene({
  exchange,
  candles,
  callouts,
}: IsometricCandleSceneProps) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const calloutElsRef = useRef<Record<string, HTMLDivElement | null>>({});
  const [webglFailed, setWebglFailed] = useState(false);
  const [hovered, setHovered] = useState<HoveredCandleInfo | null>(null);

  // Latest target data refs so the Three.js loop smoothly morphs without recreating WebGL context
  const targetCandlesRef = useRef<HeroCandle[]>(candles);
  const calloutsRef = useRef<HeroCalloutPin[]>(callouts);
  targetCandlesRef.current = candles;
  calloutsRef.current = callouts;

  const accessibleSummary = useMemo(() => {
    if (candles.length === 0) return `${exchange.name} ${exchange.pairLabel}`;
    const first = candles[0];
    const last = candles[candles.length - 1];
    const direction = last.priceClose >= first.priceOpen ? "bullish upward" : "bearish downward";
    return `${exchange.name} ${exchange.symbol} 3D isometric candlestick chart showing a ${direction} trend across ${candles.length} sessions with ${callouts.length} anchored callouts.`;
  }, [candles, callouts.length, exchange]);

  useEffect(() => {
    const container = hostRef.current;
    if (!container) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setWebglFailed(true);
      return;
    }

    const reducedMotionQuery = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    );
    let prefersReducedMotion = reducedMotionQuery.matches;
    const onMotionChange = (e: MediaQueryListEvent) => {
      prefersReducedMotion = e.matches;
    };
    reducedMotionQuery.addEventListener("change", onMotionChange);

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.02;
    renderer.setClearColor(0x000000, 0);
    renderer.domElement.style.display = "block";
    renderer.domElement.style.width = "100%";
    renderer.domElement.style.height = "100%";
    container.appendChild(renderer.domElement);

    const scene = new THREE.Scene();

    const camera = new THREE.OrthographicCamera(-8, 8, 5, -5, 0.1, 100);

    // Soft editorial three-point matte studio lighting (strictly zero glow/bloom)
    const ambient = new THREE.AmbientLight(0xe4ecf6, 0.72);
    scene.add(ambient);

    const hemi = new THREE.HemisphereLight(0xf6f9fd, 0x1b222e, 0.76);
    scene.add(hemi);

    // Primary upper-front-left key light creates crisp top/left/right tonal planes
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.48);
    keyLight.position.set(-16, 24, 9);
    scene.add(keyLight);

    // Subtle cool front-right fill keeps shaded faces rich and saturated (never muddy)
    const fillLight = new THREE.DirectionalLight(0xb8c6da, 0.44);
    fillLight.position.set(14, 9, 16);
    scene.add(fillLight);

    // Faint radial-fading isometric perspective grid floor
    const grid = createFadingIsometricGrid();
    scene.add(grid);

    // Shared geometries
    const prismGeom = createChamferedPrismGeometry(
      CANDLE_WIDTH,
      CANDLE_DEPTH,
      0.04,
    );
    const wickGeom = new THREE.CylinderGeometry(0.052, 0.052, 1, 14);
    const shadowGeom = new THREE.PlaneGeometry(1.18, 1.18);
    shadowGeom.rotateX(-Math.PI / 2);

    const shadowTex = createContactShadowTexture();
    const shadowMat = new THREE.MeshBasicMaterial({
      map: shadowTex ?? undefined,
      color: 0x05070b,
      transparent: true,
      opacity: shadowTex ? 0.62 : 0.16,
      depthWrite: false,
    });

    const candleCount = Math.max(18, targetCandlesRef.current.length);

    interface CandleRig {
      bodyMesh: THREE.Mesh<THREE.ExtrudeGeometry, THREE.MeshStandardMaterial>;
      wickMesh: THREE.Mesh<THREE.CylinderGeometry, THREE.MeshStandardMaterial>;
      shadowMesh: THREE.Mesh<THREE.PlaneGeometry, THREE.MeshBasicMaterial>;
      open: number;
      high: number;
      low: number;
      close: number;
    }

    const rigs: CandleRig[] = [];
    const pickTargets: THREE.Object3D[] = [];
    const candlesGroup = new THREE.Group();
    scene.add(candlesGroup);

    const initialBars = targetCandlesRef.current;

    for (let i = 0; i < candleCount; i += 1) {
      const seed = initialBars[i] ?? initialBars[initialBars.length - 1];
      const isBull = seed.close >= seed.open;
      const baseColor = isBull ? BULL_COLOR : BEAR_COLOR;

      // Pure matte MeshStandardMaterial (emissive 0, high roughness, tiny metalness)
      const bodyMat = new THREE.MeshStandardMaterial({
        color: baseColor,
        roughness: 0.82,
        metalness: 0.03,
        emissive: 0x000000,
        emissiveIntensity: 0,
      });

      const wickMat = new THREE.MeshStandardMaterial({
        color: baseColor,
        roughness: 0.85,
        metalness: 0.02,
        emissive: 0x000000,
        emissiveIntensity: 0,
      });

      const bodyMesh = new THREE.Mesh(prismGeom, bodyMat);
      bodyMesh.userData = { candleIndex: i };
      const wickMesh = new THREE.Mesh(wickGeom, wickMat);
      wickMesh.userData = { candleIndex: i };
      const shadowMesh = new THREE.Mesh(shadowGeom, shadowMat);

      const x = candleX(i, candleCount);
      bodyMesh.position.x = x;
      wickMesh.position.x = x;
      shadowMesh.position.set(x, 0.015, 0);

      candlesGroup.add(bodyMesh, wickMesh, shadowMesh);
      pickTargets.push(bodyMesh, wickMesh);

      rigs.push({
        bodyMesh,
        wickMesh,
        shadowMesh,
        open: seed.open,
        high: seed.high,
        low: seed.low,
        close: seed.close,
      });
    }

    // Smooth light-gray moving-average / trend ribbon
    const trendMat = new THREE.MeshStandardMaterial({
      color: 0xb6c0ce,
      roughness: 0.9,
      metalness: 0.0,
      transparent: true,
      opacity: 0.78,
      emissive: 0x000000,
      emissiveIntensity: 0,
    });

    const trendPoints: THREE.Vector3[] = Array.from(
      { length: candleCount },
      (_, i) => new THREE.Vector3(candleX(i, candleCount), 2.5, 0.44),
    );
    let trendMesh: THREE.Mesh | null = null;

    const rebuildTrendTube = () => {
      const curve = new THREE.CatmullRomCurve3(trendPoints, false, "catmullrom", 0.5);
      const nextGeom = new THREE.TubeGeometry(curve, 128, 0.034, 8, false);
      if (!trendMesh) {
        trendMesh = new THREE.Mesh(nextGeom, trendMat);
        scene.add(trendMesh);
      } else {
        trendMesh.geometry.dispose();
        trendMesh.geometry = nextGeom;
      }
    };

    // Camera & subtle interactive state
    let width = container.clientWidth || 900;
    let height = container.clientHeight || 460;

    const updateFrustum = () => {
      width = Math.max(1, container.clientWidth);
      height = Math.max(1, container.clientHeight);
      renderer.setSize(width, height, false);
      const aspect = width / height;
      const frustumHeight = Math.max(12.6, 18.4 / aspect);
      const frustumWidth = frustumHeight * aspect;
      camera.left = -frustumWidth / 2;
      camera.right = frustumWidth / 2;
      camera.top = frustumHeight / 2;
      camera.bottom = -frustumHeight / 2;
      camera.updateProjectionMatrix();
    };
    updateFrustum();

    const resizeObserver = new ResizeObserver(() => {
      updateFrustum();
      needsTrendRebuild = true;
    });
    resizeObserver.observe(container);

    // Interactive orbit drag + subtle pointer parallax + candle raycasting
    let dragYaw = 0;
    let dragPitch = 0;
    let targetDragYaw = 0;
    let targetDragPitch = 0;
    let hoverParallaxX = 0;
    let hoverParallaxY = 0;
    let isDragging = false;
    let lastPointerX = 0;
    let lastPointerY = 0;
    let hoveredIndex = -1;

    const raycaster = new THREE.Raycaster();
    const pointerNdc = new THREE.Vector2(-9, -9);

    const onPointerDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      isDragging = true;
      lastPointerX = e.clientX;
      lastPointerY = e.clientY;
      renderer.domElement.setPointerCapture(e.pointerId);
    };

    const onPointerMove = (e: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect();
      if (rect.width <= 0 || rect.height <= 0) return;

      const nx = ((e.clientX - rect.left) / rect.width) * 2 - 1;
      const ny = -(((e.clientY - rect.top) / rect.height) * 2 - 1);
      pointerNdc.set(nx, ny);

      if (isDragging) {
        const dx = e.clientX - lastPointerX;
        const dy = e.clientY - lastPointerY;
        lastPointerX = e.clientX;
        lastPointerY = e.clientY;
        targetDragYaw = Math.max(
          -0.24,
          Math.min(0.24, targetDragYaw - dx * 0.0024),
        );
        targetDragPitch = Math.max(
          -0.14,
          Math.min(0.16, targetDragPitch + dy * 0.0022),
        );
      } else if (!prefersReducedMotion) {
        hoverParallaxX = nx * 0.032;
        hoverParallaxY = ny * 0.02;
      }

      // Raycast hover detection
      raycaster.setFromCamera(pointerNdc, camera);
      const hits = raycaster.intersectObjects(pickTargets, false);
      const nextIdx =
        hits.length > 0 && typeof hits[0].object.userData.candleIndex === "number"
          ? (hits[0].object.userData.candleIndex as number)
          : -1;

      if (nextIdx !== hoveredIndex) {
        hoveredIndex = nextIdx;
        if (nextIdx >= 0 && targetCandlesRef.current[nextIdx]) {
          const c = targetCandlesRef.current[nextIdx];
          setHovered({
            index: nextIdx,
            isBull: c.close >= c.open,
            open: c.priceOpen,
            high: c.priceHigh,
            low: c.priceLow,
            close: c.priceClose,
          });
          renderer.domElement.style.cursor = isDragging ? "grabbing" : "pointer";
        } else {
          setHovered(null);
          renderer.domElement.style.cursor = isDragging ? "grabbing" : "grab";
        }
      }
    };

    const onPointerUp = (e: PointerEvent) => {
      if (!isDragging) return;
      isDragging = false;
      try {
        renderer.domElement.releasePointerCapture(e.pointerId);
      } catch {
        // Ignore if capture was already released
      }
      renderer.domElement.style.cursor = hoveredIndex >= 0 ? "pointer" : "grab";
    };

    const onPointerLeave = () => {
      hoverParallaxX = 0;
      hoverParallaxY = 0;
      if (hoveredIndex !== -1) {
        hoveredIndex = -1;
        setHovered(null);
      }
      renderer.domElement.style.cursor = "grab";
    };

    const onDoubleClick = () => {
      targetDragYaw = 0;
      targetDragPitch = 0;
    };

    renderer.domElement.style.cursor = "grab";
    renderer.domElement.addEventListener("pointerdown", onPointerDown);
    renderer.domElement.addEventListener("pointermove", onPointerMove);
    renderer.domElement.addEventListener("pointerup", onPointerUp);
    renderer.domElement.addEventListener("pointercancel", onPointerUp);
    renderer.domElement.addEventListener("pointerleave", onPointerLeave);
    renderer.domElement.addEventListener("dblclick", onDoubleClick);

    const projVec = new THREE.Vector3();
    let needsTrendRebuild = true;
    let rafId = 0;

    const applyCandlesAndTrend = (instant: boolean) => {
      const targets = targetCandlesRef.current;
      const lerpAlpha = instant ? 1 : 0.14;
      let maxDelta = 0;

      for (let i = 0; i < rigs.length; i += 1) {
        const rig = rigs[i];
        const target = targets[i] ?? targets[targets.length - 1];
        if (!target) continue;

        const dO = target.open - rig.open;
        const dH = target.high - rig.high;
        const dL = target.low - rig.low;
        const dC = target.close - rig.close;
        maxDelta = Math.max(
          maxDelta,
          Math.abs(dO),
          Math.abs(dH),
          Math.abs(dL),
          Math.abs(dC),
        );

        rig.open += dO * lerpAlpha;
        rig.high += dH * lerpAlpha;
        rig.low += dL * lerpAlpha;
        rig.close += dC * lerpAlpha;

        const isBull = target.close >= target.open;
        const isHov = hoveredIndex === i;
        const targetHex = isBull
          ? isHov
            ? BULL_HOVER_COLOR
            : BULL_COLOR
          : isHov
            ? BEAR_HOVER_COLOR
            : BEAR_COLOR;

        if (rig.bodyMesh.material.color.getHex() !== targetHex) {
          rig.bodyMesh.material.color.setHex(targetHex);
          rig.wickMesh.material.color.setHex(targetHex);
        }

        const bodyBottom = mapHeight(Math.min(rig.open, rig.close));
        const bodyTop = mapHeight(Math.max(rig.open, rig.close));
        const bodyHeight = Math.max(0.36, bodyTop - bodyBottom);
        const bodyMidY = (bodyTop + bodyBottom) * 0.5;

        const wickBottom = mapHeight(rig.low);
        const wickTop = mapHeight(rig.high);
        const wickHeight = Math.max(bodyHeight + 0.3, wickTop - wickBottom);
        const wickMidY = (wickTop + wickBottom) * 0.5;

        const hoverLift = isHov && !prefersReducedMotion ? 0.08 : 0;

        rig.bodyMesh.scale.set(1, bodyHeight, 1);
        rig.bodyMesh.position.y = bodyMidY + hoverLift;

        rig.wickMesh.scale.set(1, wickHeight, 1);
        rig.wickMesh.position.y = wickMidY + hoverLift;

        const shadowScale = Math.max(0.7, 1.15 - (wickBottom - 0.6) * 0.07);
        rig.shadowMesh.scale.set(shadowScale, 1, shadowScale);
      }

      if (maxDelta > 0.0025 || needsTrendRebuild) {
        const mids = rigs.map((r) => (r.open + r.close) * 0.5);
        for (let i = 0; i < mids.length; i += 1) {
          const prev = mids[Math.max(0, i - 1)];
          const prev2 = mids[Math.max(0, i - 2)];
          const next = mids[Math.min(mids.length - 1, i + 1)];
          const smoothed =
            prev2 * 0.14 + prev * 0.28 + mids[i] * 0.36 + next * 0.22;
          trendPoints[i].set(
            candleX(i, rigs.length),
            mapHeight(smoothed),
            0.46,
          );
        }
        rebuildTrendTube();
        needsTrendRebuild = false;
      }
    };

    const projectCallouts = () => {
      const pins = calloutsRef.current;
      for (const pin of pins) {
        const el = calloutElsRef.current[pin.id];
        const rig = rigs[pin.candleIndex];
        if (!el || !rig) continue;

        const anchorY =
          pin.position === "above"
            ? mapHeight(rig.high) + 0.14
            : mapHeight(rig.low) - 0.14;

        projVec.set(candleX(pin.candleIndex, rigs.length), anchorY, 0);
        projVec.project(camera);

        const sx = (projVec.x * 0.5 + 0.5) * width;
        const sy = (-projVec.y * 0.5 + 0.5) * height;

        // Account for stem + pill height above/below anchor so pins never clip at canvas edges
        const topPad = pin.position === "above" ? (pin.stemPx ?? 28) + 38 : 20;
        const bottomPad = pin.position === "below" ? (pin.stemPx ?? 28) + 38 : 20;
        const clampedX = Math.max(108, Math.min(width - 108, sx));
        const clampedY = Math.max(topPad, Math.min(height - bottomPad, sy));

        el.style.transform = `translate3d(${clampedX.toFixed(1)}px, ${clampedY.toFixed(1)}px, 0)`;
        el.style.opacity = "1";
      }
    };

    // Initial instant placement so first paint has zero pop-in jump
    applyCandlesAndTrend(true);

    const renderFrame = () => {
      const damp = prefersReducedMotion ? 1 : 0.09;
      dragYaw += (targetDragYaw + hoverParallaxX - dragYaw) * damp;
      dragPitch += (targetDragPitch + hoverParallaxY - dragPitch) * damp;

      const yaw = BASE_YAW + dragYaw;
      const pitch = Math.max(0.24, Math.min(0.68, BASE_PITCH + dragPitch));

      camera.position.set(
        CAMERA_TARGET.x + CAMERA_RADIUS * Math.sin(yaw) * Math.cos(pitch),
        CAMERA_TARGET.y + CAMERA_RADIUS * Math.sin(pitch),
        CAMERA_TARGET.z + CAMERA_RADIUS * Math.cos(yaw) * Math.cos(pitch),
      );
      camera.lookAt(CAMERA_TARGET);

      applyCandlesAndTrend(prefersReducedMotion);
      renderer.render(scene, camera);
      projectCallouts();

      rafId = window.requestAnimationFrame(renderFrame);
    };

    rafId = window.requestAnimationFrame(renderFrame);

    return () => {
      window.cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      reducedMotionQuery.removeEventListener("change", onMotionChange);
      renderer.domElement.removeEventListener("pointerdown", onPointerDown);
      renderer.domElement.removeEventListener("pointermove", onPointerMove);
      renderer.domElement.removeEventListener("pointerup", onPointerUp);
      renderer.domElement.removeEventListener("pointercancel", onPointerUp);
      renderer.domElement.removeEventListener("pointerleave", onPointerLeave);
      renderer.domElement.removeEventListener("dblclick", onDoubleClick);

      prismGeom.dispose();
      wickGeom.dispose();
      shadowGeom.dispose();
      shadowMat.dispose();
      shadowTex?.dispose();
      grid.geometry.dispose();
      (grid.material as THREE.Material).dispose();
      trendMesh?.geometry.dispose();
      trendMat.dispose();

      for (const rig of rigs) {
        rig.bodyMesh.material.dispose();
        rig.wickMesh.material.dispose();
      }

      renderer.dispose();
      if (renderer.domElement.parentNode === container) {
        container.removeChild(renderer.domElement);
      }
    };
  }, []);

  return (
    <figure className="relative h-full w-full min-h-[340px] select-none overflow-hidden">
      <figcaption className="sr-only">{accessibleSummary}</figcaption>

      {/* Three.js Canvas Mount or Seamless Isometric SVG Fallback */}
      {webglFailed ? (
        <div className="h-full w-full">
          <IsometricSvgFallback candles={candles} callouts={callouts} />
        </div>
      ) : (
        <>
          <div
            ref={hostRef}
            className="h-full w-full"
            aria-label={`${exchange.name} ${exchange.symbol} interactive 3D isometric candlestick chart. Drag to subtly tilt, double-click to reset view.`}
          />

          {/* Razor-sharp DOM-projected editorial callout pins */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0 overflow-hidden"
          >
            {callouts.map((pin) => {
              const isAbove = pin.position === "above";
              const isBuy = pin.side === "BUY";
              const stemHeight = pin.stemPx ?? 28;

              return (
                <div
                  key={`${exchange.id}-${pin.id}`}
                  ref={(node) => {
                    calloutElsRef.current[pin.id] = node;
                  }}
                  style={{ opacity: 0 }}
                  className="absolute left-0 top-0 will-change-transform transition-opacity duration-200"
                >
                  {isAbove ? (
                    <div className="flex -translate-x-1/2 -translate-y-full flex-col items-center">
                      <div className="flex items-center gap-1.5 whitespace-nowrap rounded-md border border-white/[0.11] bg-[#191F28]/95 px-2.5 py-1 text-[11.5px] font-medium tracking-[-0.01em] text-[#E6EDF3] shadow-[0_8px_20px_rgba(0,0,0,0.45)]">
                        <span
                          className={
                            isBuy
                              ? "text-[9px] leading-none text-[#34B37B]"
                              : "text-[9px] leading-none text-[#DF4A52]"
                          }
                        >
                          {isBuy ? "▲" : "▼"}
                        </span>
                        <span>
                          {pin.agent}: {pin.actionText}
                        </span>
                      </div>
                      <div
                        style={{ height: `${stemHeight}px` }}
                        className="w-px bg-white/25"
                      />
                      <span className="h-[5px] w-[5px] rounded-full bg-[#9AA5B4]" />
                    </div>
                  ) : (
                    <div className="flex -translate-x-1/2 flex-col items-center">
                      <span className="h-[5px] w-[5px] rounded-full bg-[#9AA5B4]" />
                      <div
                        style={{ height: `${stemHeight}px` }}
                        className="w-px bg-white/25"
                      />
                      <div className="flex items-center gap-1.5 whitespace-nowrap rounded-md border border-white/[0.11] bg-[#191F28]/95 px-2.5 py-1 text-[11.5px] font-medium tracking-[-0.01em] text-[#E6EDF3] shadow-[0_8px_20px_rgba(0,0,0,0.45)]">
                        <span
                          className={
                            isBuy
                              ? "text-[9px] leading-none text-[#34B37B]"
                              : "text-[9px] leading-none text-[#DF4A52]"
                          }
                        >
                          {isBuy ? "▲" : "▼"}
                        </span>
                        <span>
                          {pin.agent}: {pin.actionText}
                        </span>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {/* Minimal hover OHLC chip (only visible on active candle hover — zero resting clutter) */}
          {hovered ? (
            <div
              role="status"
              aria-live="off"
              className="pointer-events-none absolute left-2 top-2 inline-flex items-center gap-3 rounded-lg border border-white/[0.08] bg-[#181D25]/95 px-3 py-1.5 text-[11px] text-[#8B949E] shadow-[0_6px_16px_rgba(0,0,0,0.35)]"
            >
              <span className="font-semibold tracking-[0.04em] text-[#F0F6FC]">
                {exchange.name} · {exchange.symbol}
              </span>
              <span className="tabular-nums-mono">
                O{" "}
                <span className="text-[#C9D1D9]">
                  {formatReadoutPrice(hovered.open)}
                </span>
              </span>
              <span className="tabular-nums-mono">
                H{" "}
                <span className="text-[#C9D1D9]">
                  {formatReadoutPrice(hovered.high)}
                </span>
              </span>
              <span className="tabular-nums-mono">
                L{" "}
                <span className="text-[#C9D1D9]">
                  {formatReadoutPrice(hovered.low)}
                </span>
              </span>
              <span className="tabular-nums-mono">
                C{" "}
                <span
                  className={
                    hovered.isBull ? "text-[#34B37B]" : "text-[#DF4A52]"
                  }
                >
                  {formatReadoutPrice(hovered.close)}
                </span>
              </span>
            </div>
          ) : null}
        </>
      )}
    </figure>
  );
}

export default IsometricCandleScene;
