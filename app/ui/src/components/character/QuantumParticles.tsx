import { useRef, useMemo } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';
import { lerp } from '../../lib/utils';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const PARTICLE_COUNT = 2048;
const SPREAD = 3;
const VORTEX_RADIUS_INNER = 0.3;
const VORTEX_RADIUS_OUTER = 1.2;

// ---------------------------------------------------------------------------
// State classifier — derives a VFX mode from raw store selectors.
// Zero artificial timers or fake progress; every branch is live-backed.
// ---------------------------------------------------------------------------

type VfxState = 'idle' | 'research' | 'rendering' | 'failed' | 'completed' | 'default';

function classifyVfx(stage: string | null, phase: string, mood: string): VfxState {
  if (phase === 'failed' || mood === 'react_negative') return 'failed';
  if (phase === 'idle') return 'idle';
  if (phase === 'completed' || mood === 'triumph') return 'completed';
  if (stage === 'research' || stage === 'planner') return 'research';
  if (stage === 'video_generation') return 'rendering';
  return 'default';
}

// ---------------------------------------------------------------------------
// QuantumParticles
// ---------------------------------------------------------------------------

export default function QuantumParticles() {
  // ── Store selectors (atomic, no cascade) ────────────────────────────
  const currentStage = usePipelineStore((s) => s.currentStage);
  const phase = usePipelineStore((s) => s.phase);
  const guardianMood = usePipelineStore((s) => s.guardianMood);

  // ── Three.js refs (mutable, never re-render the component) ─────────
  const geoRef = useRef<THREE.BufferGeometry>(null);
  const matRef = useRef<THREE.PointsMaterial>(null);

  // ── Pre-allocated animation buffers ────────────────────────────────
  const targetPositions = useRef(new Float32Array(PARTICLE_COUNT * 3));
  const originPositions = useRef(new Float32Array(PARTICLE_COUNT * 3));
  const phases = useRef(new Float32Array(PARTICLE_COUNT));

  const anim = useRef({
    state: 'idle' as VfxState,
    size: 0.03,
    opacity: 0.6,
    lerpSpeed: 2,
  });

  // ── Initialize position array once ─────────────────────────────────
  const positions = useMemo(() => {
    const arr = new Float32Array(PARTICLE_COUNT * 3);
    const origin = originPositions.current;
    const ph = phases.current;

    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const idx = i * 3;
      const x = (Math.random() - 0.5) * SPREAD;
      const y = (Math.random() - 0.5) * SPREAD;
      const z = (Math.random() - 0.5) * SPREAD;
      arr[idx] = x;
      arr[idx + 1] = y;
      arr[idx + 2] = z;
      origin[idx] = x;
      origin[idx + 1] = y;
      origin[idx + 2] = z;
      ph[i] = Math.random() * Math.PI * 2;
    }
    return arr;
  }, []);

  // ── Per-frame physics (no React state writes) ──────────────────────
  useFrame((state, delta) => {
    const geo = geoRef.current;
    const mat = matRef.current;
    if (!geo || !mat) return;

    const t = state.clock.elapsedTime;
    const vfx = classifyVfx(currentStage, phase, guardianMood);

    // Detect state transition for lerp-speed boost.
    const isNew = anim.current.state !== vfx;
    if (isNew) anim.current.state = vfx;

    const ls = isNew ? 4 : anim.current.lerpSpeed;
    const dtLS = ls * delta;

    // Write target positions for every particle.
    const targets = targetPositions.current;
    const ph = phases.current;
    const origin = originPositions.current;
    const pos = positions;

    for (let i = 0; i < PARTICLE_COUNT; i++) {
      const idx = i * 3;
      const p = ph[i];

      switch (vfx) {
        // ── Idle / Silence ───────────────────────────────────────────
        case 'idle': {
          const waveX = Math.sin(t * 0.3 + p) * 0.15;
          const waveY = Math.sin(t * 0.2 + p * 1.3) * 0.1;
          const waveZ = Math.cos(t * 0.25 + p * 0.7) * 0.15;
          targets[idx] = origin[idx] + waveX;
          targets[idx + 1] = origin[idx + 1] + waveY;
          targets[idx + 2] = origin[idx + 2] + waveZ;
          break;
        }

        // ── Research — vortex / data rings ───────────────────────────
        case 'research': {
          const angle = (i / PARTICLE_COUNT) * Math.PI * 2 + t * 0.6 + p * 0.1;
          const radius = VORTEX_RADIUS_INNER + (i % 8) * 0.04;
          const height = (i / PARTICLE_COUNT - 0.5) * 0.6;
          targets[idx] = Math.cos(angle) * radius;
          targets[idx + 1] = height + Math.sin(t * 0.4 + p) * 0.05;
          targets[idx + 2] = Math.sin(angle) * radius;
          break;
        }

        // ── Rendering — high-energy orbit ────────────────────────────
        case 'rendering': {
          const speed = 1.2 + Math.sin(p) * 0.5;
          const angleR = t * speed + p * 2;
          const orbitR = 0.4 + Math.sin(i * 0.3 + t) * 0.5;
          const hOff = Math.sin(t * 0.8 + p * 1.5) * 0.7;
          const jitterR = Math.sin(t * 3 + p * 5) * 0.08;
          targets[idx] = Math.cos(angleR) * orbitR + jitterR;
          targets[idx + 1] = hOff + jitterR;
          targets[idx + 2] = Math.sin(angleR) * orbitR + jitterR;
          break;
        }

        // ── Failure / warning — scatter + flicker ────────────────────
        case 'failed': {
          const scatter = 1.5 + 0.5 * Math.sin(t * 0.5 + p);
          targets[idx] = origin[idx] * scatter + Math.sin(t + p) * 0.2;
          targets[idx + 1] = origin[idx + 1] * scatter + Math.cos(t * 0.7 + p) * 0.2;
          targets[idx + 2] = origin[idx + 2] * scatter + Math.sin(t * 0.9 + p * 1.1) * 0.2;
          break;
        }

        // ── Completed — settling ring ────────────────────────────────
        case 'completed': {
          const angleC = (i / PARTICLE_COUNT) * Math.PI * 2 + t * 0.08;
          const radiusC = 0.2 + (i % 12) * 0.03;
          const hC = Math.sin(i * 0.5 + t * 0.1) * 0.15;
          targets[idx] = Math.cos(angleC) * radiusC;
          targets[idx + 1] = hC;
          targets[idx + 2] = Math.sin(angleC) * radiusC;
          break;
        }

        // ── Active default — mild contract ───────────────────────────
        default: {
          targets[idx] = origin[idx] * 0.5 + Math.sin(t * 0.4 + p) * 0.1;
          targets[idx + 1] = origin[idx + 1] * 0.5 + Math.sin(t * 0.3 + p * 0.7) * 0.1;
          targets[idx + 2] = origin[idx + 2] * 0.5 + Math.sin(t * 0.5 + p * 1.3) * 0.1;
          break;
        }
      }

      // ── LERP current → target ──────────────────────────────────────
      pos[idx] = lerp(pos[idx], targets[idx], dtLS);
      pos[idx + 1] = lerp(pos[idx + 1], targets[idx + 1], dtLS);
      pos[idx + 2] = lerp(pos[idx + 2], targets[idx + 2], dtLS);
    }

    // ── Material animation ───────────────────────────────────────────
    const a = anim.current;
    let tSize = 0.03;
    let tOp = 0.6;

    switch (vfx) {
      case 'idle':
        tSize = 0.03;
        tOp = 0.5;
        break;
      case 'research':
        tSize = 0.025;
        tOp = 0.5;
        break;
      case 'rendering':
        tSize = 0.035 + 0.025 * Math.abs(Math.sin(t * 2));
        tOp = 0.8;
        break;
      case 'failed':
        tSize = 0.04;
        tOp = 0.2 + 0.4 * Math.abs(Math.sin(t * 4));
        break;
      case 'completed':
        tSize = 0.02;
        tOp = 0.3;
        break;
      default:
        tSize = 0.03;
        tOp = 0.5;
    }

    a.size = lerp(a.size, tSize, delta * 3);
    a.opacity = lerp(a.opacity, tOp, delta * 3);
    a.lerpSpeed = lerp(a.lerpSpeed, isNew ? 4 : 2, delta * 2);

    mat.size = a.size;
    mat.opacity = a.opacity;

    // ── Flag for GPU ─────────────────────────────────────────────────
    geo.attributes.position.needsUpdate = true;
  });

  // ── Scene graph ────────────────────────────────────────────────────
  return (
    <points>
      <bufferGeometry ref={geoRef}>
        <bufferAttribute
          attach="attributes-position"
          count={PARTICLE_COUNT}
          array={positions}
          itemSize={3}
        />
      </bufferGeometry>
      <pointsMaterial
        ref={matRef}
        color="#ffffff"
        size={0.03}
        transparent
        opacity={0.6}
        blending={THREE.AdditiveBlending}
        sizeAttenuation
        depthWrite={false}
      />
    </points>
  );
}
