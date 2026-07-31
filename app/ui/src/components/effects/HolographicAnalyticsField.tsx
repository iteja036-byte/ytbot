// ---------------------------------------------------------------------------
// HolographicAnalyticsField — data-driven procedural particle analytics viz
//
// Renders a floating cloud of instanced low-poly geometries that react to
// real-time Presence Protocol telemetry:
//
//   itemsProcessed  →  bright ripple / scale burst on a random cluster
//   itemsRejected   →  localized amber dissolve + outward drift
//   vibe.energy     →  orbit speed & dispersion radius
//   confidence      →  base emissive intensity
// ---------------------------------------------------------------------------

import { useRef, useMemo } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import type { ColorVector } from '../../core/use-visual-intent';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const PARTICLE_COUNT = 250;

const BURST_DURATION = 0.6;
const BURST_SCALE_BOOST = 2.5;
const BURST_CLUSTER_SIZE = 18;

const DISSOLVE_DURATION = 1.2;
const DISSOLVE_DRIFT_SPEED = 1.2;
const DISSOLVE_CLUSTER_SIZE = 14;

const EMISSIVE_MIN = 0.05;
const EMISSIVE_MAX = 0.5;

const CLUSTER_RADIUS = 1.0;

const WARN_COLOR = new THREE.Color(1.0, 0.55, 0.0);

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface HolographicAnalyticsFieldProps {
  metrics: { itemsProcessed: number; itemsRejected: number } | null;
  confidence: number;
  energy: number;
  color: ColorVector;
}

// ---------------------------------------------------------------------------
// Internal data helpers
// ---------------------------------------------------------------------------

function randomParticleIndex(): number {
  return Math.floor(Math.random() * PARTICLE_COUNT);
}

function fillCluster(center: number, count: number): number[] {
  const indices: number[] = [center];
  const attempts = count * 4;
  for (let i = 0; i < attempts && indices.length < count; i++) {
    const idx = randomParticleIndex();
    if (!indices.includes(idx)) {
      indices.push(idx);
    }
  }
  return indices;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function HolographicAnalyticsField({
  metrics,
  confidence,
  energy,
  color,
}: HolographicAnalyticsFieldProps) {
  // --------------------------------------------------
  // Persistent particle data  (Float32Arrays for cache locality)
  // --------------------------------------------------

  const pd = useRef(
    (() => {
      const N = PARTICLE_COUNT;
      const basePos = new Float32Array(N * 3);
      const driftVel = new Float32Array(N * 3);
      const phases = new Float32Array(N);
      const orbitSpeeds = new Float32Array(N);
      const baseSizes = new Float32Array(N);
      const burstTimers = new Float32Array(N).fill(-1);
      const dissolveTimers = new Float32Array(N).fill(-1);
      const dissolveOrigins = new Float32Array(N * 3);

      for (let i = 0; i < N; i++) {
        const angle = Math.random() * Math.PI * 2;
        const radius = 0.6 + Math.random() * 2.0;
        basePos[i * 3]     = Math.cos(angle) * radius;
        basePos[i * 3 + 1] = (Math.random() - 0.5) * 0.9;
        basePos[i * 3 + 2] = Math.sin(angle) * radius;

        driftVel[i * 3]     = (Math.random() - 0.5) * 0.008;
        driftVel[i * 3 + 1] = (Math.random() - 0.5) * 0.008;
        driftVel[i * 3 + 2] = (Math.random() - 0.5) * 0.008;

        phases[i]     = Math.random() * Math.PI * 2;
        orbitSpeeds[i] = 0.15 + Math.random() * 0.4;
        baseSizes[i]   = 0.25 + Math.random() * 0.5;
      }

      return {
        basePos, driftVel, phases, orbitSpeeds, baseSizes,
        burstTimers, dissolveTimers, dissolveOrigins,
        dummy: new THREE.Object3D(),
        color3: new THREE.Color(),
      };
    })(),
  );

  // --------------------------------------------------
  // Delta tracking
  // --------------------------------------------------

  const deltaRef = useRef({ processed: 0, rejected: 0 });

  // --------------------------------------------------
  // Instanced mesh refs
  // --------------------------------------------------

  const meshRef = useRef<THREE.InstancedMesh>(null);

  // --------------------------------------------------
  // Colour  (memoised THREE.Color)
  // --------------------------------------------------

  const color3 = useMemo(
    () => new THREE.Color(color.r, color.g, color.b),
    [color.r, color.g, color.b],
  );

  // --------------------------------------------------
  // Geometry & material  (memoised)
  // --------------------------------------------------

  const geometry = useMemo(() => new THREE.IcosahedronGeometry(0.06, 0), []);
  const material = useMemo(
    () =>
      new THREE.MeshPhysicalMaterial({
        color: color3,
        emissive: color3,
        emissiveIntensity: EMISSIVE_MIN,
        metalness: 0.4,
        roughness: 0.3,
        transparent: true,
        opacity: 0.85,
      }),
    // colour properties are mutated in useFrame; no need to re-create.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );

  // --------------------------------------------------
  // useFrame  —  animation + delta detection + effects
  // --------------------------------------------------

  useFrame((_state, delta) => {
    const mesh = meshRef.current;
    if (!mesh) return;

    const data = pd.current;
    const now = performance.now() / 1000; // seconds

    const t = now;
    const energyScale = 0.4 + energy * 0.6;
    const dispersionBase = 0.6 + energy * 0.8;

    // ---- detect deltas ------------------------------------------------

    const prev = deltaRef.current;
    const proc = metrics?.itemsProcessed ?? 0;
    const rej  = metrics?.itemsRejected ?? 0;

    if (proc > prev.processed) {
      prev.processed = proc;
      const center = randomParticleIndex();
      for (const idx of fillCluster(center, BURST_CLUSTER_SIZE)) {
        data.burstTimers[idx] = BURST_DURATION;
      }
    }

    if (rej > prev.rejected) {
      prev.rejected = rej;
      const center = randomParticleIndex();
      const ci = center * 3;
      const cx = data.basePos[ci];
      const cy = data.basePos[ci + 1];
      const cz = data.basePos[ci + 2];
      for (const idx of fillCluster(center, DISSOLVE_CLUSTER_SIZE)) {
        data.dissolveTimers[idx] = DISSOLVE_DURATION;
        data.dissolveOrigins[idx * 3]     = cx;
        data.dissolveOrigins[idx * 3 + 1] = cy;
        data.dissolveOrigins[idx * 3 + 2] = cz;
      }
    }

    // ---- update each particle -----------------------------------------

    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const i3 = i * 3;

      // Orbit / drift position.
      const phase = data.phases[i] + t * data.orbitSpeeds[i] * energyScale;
      const orbitX = Math.cos(phase) * 0.15;
      const orbitZ = Math.sin(phase) * 0.15;

      let px = data.basePos[i3]     + orbitX;
      let py = data.basePos[i3 + 1] + Math.sin(phase * 0.7) * 0.08;
      let pz = data.basePos[i3 + 2] + orbitZ;

      // ---- dissolve effect --------------------------------------------
      const dt = data.dissolveTimers[i];
      let dissolveActive = dt > 0;
      if (dissolveActive) {
        const frac = Math.min(dt / DISSOLVE_DURATION, 1);
        const eased = 1 - (1 - frac) * (1 - frac); // ease-out quad
        const ox = data.dissolveOrigins[i3];
        const oy = data.dissolveOrigins[i3 + 1];
        const oz = data.dissolveOrigins[i3 + 2];
        const dirX = px - ox;
        const dirY = py - oy;
        const dirZ = pz - oz;
        const len = Math.sqrt(dirX * dirX + dirY * dirY + dirZ * dirZ) || 1;
        const drift = DISSOLVE_DRIFT_SPEED * eased * 0.4;
        px += (dirX / len) * drift;
        py += (dirY / len) * drift;
        pz += (dirZ / len) * drift;

        data.dissolveTimers[i] = dt - delta;
        if (data.dissolveTimers[i] <= 0) {
          data.dissolveTimers[i] = -1;
        }
      }

      // ---- dispersion from energy -------------------------------------
      const dispersion = dispersionBase + (data.basePos[i3 + 1] * 0.3);
      px *= dispersion;
      pz *= dispersion;

      // ---- burst effect -----------------------------------------------
      const bt = data.burstTimers[i];
      let burstScale = 1;
      if (bt > 0) {
        const frac = bt / BURST_DURATION;
        burstScale = 1 + (BURST_SCALE_BOOST - 1) * frac;
        data.burstTimers[i] = bt - delta;
        if (data.burstTimers[i] <= 0) {
          data.burstTimers[i] = -1;
        }
      }

      const finalScale = data.baseSizes[i] * burstScale * (0.7 + energy * 0.3);

      // ---- instance matrix --------------------------------------------
      const dummy = data.dummy;
      dummy.position.set(px, py, pz);
      dummy.scale.set(finalScale, finalScale, finalScale);
      dummy.rotation.set(phase * 0.5, phase, phase * 0.3);
      dummy.updateMatrix();
      mesh.setMatrixAt(i, dummy.matrix);

      // ---- instance colour --------------------------------------------
      const c = data.color3;
      if (dissolveActive) {
        c.copy(WARN_COLOR);
      } else {
        c.copy(color3);
      }
      const emissiveBoost = bt > 0
        ? EMISSIVE_MAX * (bt / BURST_DURATION)
        : EMISSIVE_MIN + confidence * (EMISSIVE_MAX - EMISSIVE_MIN) * 0.6;
      c.multiplyScalar(0.6 + emissiveBoost * 0.4);
      mesh.setColorAt(i, c);
    }

    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  });

  // --------------------------------------------------
  // Render
  // --------------------------------------------------

  return (
    <instancedMesh
      ref={meshRef}
      args={[geometry, material, PARTICLE_COUNT]}
      frustumCulled={false}
    />
  );
}
