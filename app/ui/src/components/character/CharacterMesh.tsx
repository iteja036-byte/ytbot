/**
 * CharacterMesh — dynamic GLTF model loader with dual-mode audio-driven
 * blend-shape rigging.
 *
 * Mode A (Pre-computed Visemes):
 *   Binary-searches ``mouthCues`` at ``audioCurrentTime`` and maps the
 *   matched viseme label to morph target indices via ``VISEME_MAP``.
 *
 * Mode B (Real-time Audio FFT):
 *   Reads ``getByteFrequencyData`` from the ``AnalyserNode`` and converts
 *   Low / Mid / High frequency bands into expressive blend-shape weights.
 *
 * All morph target writes go through ``morphTargetInfluences[index]`` — no
 * vertex buffer modifications.
 */

import { useRef, useMemo, useEffect, Suspense } from 'react';
import { useFrame } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { useCharacterAssetStore } from '../../core/character-asset-store';
import { lerp } from '../../lib/utils';
import type { MouthCue } from '../../core/character-asset-store';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

/** Convergence rate for influence LERP (63 % settled in ~0.17 s at 60 fps). */
const SMOOTH_SPEED = 6;

const FFT_SIZE = 256;
const FREQ_BIN_COUNT = FFT_SIZE / 2;

// Frequency-band cutoffs (Hz).
const LOW_MAX = 300;
const MID_MAX = 2000;
const HIGH_MAX = 8000;

// ---------------------------------------------------------------------------
// Viseme → morph-target lookup table
//
// Each viseme label maps to one or more ARKit-compatible shape names with
// a normalised weight.  At runtime ``resolveTargets`` matches these names
// against the loaded model's ``morphTargetDictionary``.
// ---------------------------------------------------------------------------

interface VisemeEntry {
  target: string;
  weight: number;
}

const VISEME_MAP: Record<string, VisemeEntry[]> = {
  AA: [
    { target: 'jawOpen', weight: 0.8 },
    { target: 'mouthFunnel', weight: 0.3 },
  ],
  EE: [
    { target: 'jawOpen', weight: 0.3 },
    { target: 'mouthSmile', weight: 0.7 },
    { target: 'mouthLeft', weight: 0.15 },
    { target: 'mouthRight', weight: 0.15 },
  ],
  IH: [
    { target: 'jawOpen', weight: 0.2 },
    { target: 'mouthSmile', weight: 0.3 },
    { target: 'mouthFunnel', weight: 0.1 },
  ],
  OH: [
    { target: 'jawOpen', weight: 0.5 },
    { target: 'mouthFunnel', weight: 0.7 },
  ],
  OU: [
    { target: 'jawOpen', weight: 0.4 },
    { target: 'mouthPucker', weight: 0.8 },
    { target: 'mouthFunnel', weight: 0.2 },
  ],
  MM: [
    { target: 'mouthPress', weight: 0.6 },
    { target: 'jawOpen', weight: 0.1 },
  ],
  silence: [],
  rest: [],
};

// ---------------------------------------------------------------------------
// Pre-allocated buffers  —  zero GC allocation per animation frame
// ---------------------------------------------------------------------------

const freqArray = new Uint8Array(FREQ_BIN_COUNT);

// ---------------------------------------------------------------------------
// Morph target discovery
// ---------------------------------------------------------------------------

/**
 * Runtime-only properties that Three.js does not declare in its type
 * definitions but are present on every skinned mesh loaded via GLTFLoader.
 */
interface MorphTargets {
  morphTargetDictionary: Record<string, number>;
  morphTargetInfluences: number[];
}

interface MorphRig {
  mesh: THREE.SkinnedMesh;
  dict: Record<string, number>;
  influences: number[];
}

function hasMorphTargets(mesh: THREE.SkinnedMesh): mesh is THREE.SkinnedMesh & MorphTargets {
  return 'morphTargetDictionary' in mesh && 'morphTargetInfluences' in mesh;
}

function collectMorphTargets(scene: THREE.Object3D): MorphRig | null {
  let found: THREE.SkinnedMesh | null = null;
  scene.traverse((child) => {
    if (child instanceof THREE.SkinnedMesh && hasMorphTargets(child)) {
      found = child;
    }
  });
  if (!found) return null;
  const mt = found as unknown as MorphTargets;
  return {
    mesh: found,
    dict: mt.morphTargetDictionary,
    influences: mt.morphTargetInfluences,
  };
}

// ---------------------------------------------------------------------------
// Binary search — find viseme at a given audio timestamp
// ---------------------------------------------------------------------------

function findViseme(cues: MouthCue[], timeMs: number): string {
  if (cues.length === 0) return 'silence';
  let lo = 0;
  let hi = cues.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >>> 1;
    const cue = cues[mid];
    if (timeMs >= cue.startMs && timeMs < cue.endMs) return cue.viseme;
    if (timeMs < cue.startMs) hi = mid - 1;
    else lo = mid + 1;
  }
  return 'silence';
}

// ---------------------------------------------------------------------------
// Resolve a viseme label to concrete morph-target indices
// ---------------------------------------------------------------------------

interface WeightedIndex {
  index: number;
  weight: number;
}

function resolveTargets(
  viseme: string,
  dict: Record<string, number>,
): WeightedIndex[] {
  const entries = VISEME_MAP[viseme];
  if (!entries) return [];

  const result: WeightedIndex[] = [];
  const dictKeys = Object.keys(dict);

  for (const { target, weight } of entries) {
    // Exact match.
    if (target in dict) {
      result.push({ index: dict[target], weight });
      continue;
    }

    // Case-insensitive exact match.
    const lower = target.toLowerCase();
    const exactCI = dictKeys.find((k) => k.toLowerCase() === lower);
    if (exactCI !== undefined) {
      result.push({ index: dict[exactCI], weight });
      continue;
    }

    // Substring match (handles suffixed names like ``jawOpen_DEG``).
    const sub = dictKeys.find((k) => k.toLowerCase().includes(lower));
    if (sub !== undefined) {
      result.push({ index: dict[sub], weight });
    }
  }

  return result;
}

// ---------------------------------------------------------------------------
// Frequency-band analyser
// ---------------------------------------------------------------------------

interface Bands {
  low: number;
  mid: number;
  high: number;
}

function mapFrequencyBands(data: Uint8Array, sampleRate: number): Bands {
  const nyquist = sampleRate / 2;
  const binWidth = nyquist / data.length;

  const lowBins = Math.min(Math.floor(LOW_MAX / binWidth), data.length);
  const midBins = Math.min(Math.floor(MID_MAX / binWidth), data.length);
  const highBins = Math.min(Math.floor(HIGH_MAX / binWidth), data.length);

  let low = 0; let mid = 0; let high = 0;

  for (let i = 0; i < lowBins; i++) low += data[i];
  low = lowBins > 0 ? low / (lowBins * 255) : 0;

  for (let i = lowBins; i < midBins; i++) mid += data[i];
  mid = midBins > lowBins ? mid / ((midBins - lowBins) * 255) : 0;

  for (let i = midBins; i < highBins; i++) high += data[i];
  high = highBins > midBins ? high / ((highBins - midBins) * 255) : 0;

  return { low, mid, high };
}

// ---------------------------------------------------------------------------
// Reactive Fallback Placeholder
// ---------------------------------------------------------------------------

/** Simple geometric stand-in rendered while the GLTF loads. */
function PlaceholderCharacter() {
  const ref = useRef<THREE.Mesh>(null);
  useFrame((state, delta) => {
    if (ref.current) {
      ref.current.rotation.y += delta * 0.5;
      ref.current.position.y = 0.1 * Math.sin(state.clock.elapsedTime * 0.8);
    }
  });

  return (
    <mesh ref={ref} position={[0, -0.2, 0]}>
      <dodecahedronGeometry args={[0.35, 1]} />
      <meshPhysicalMaterial
        color="#1a1a3e"
        metalness={0.8}
        roughness={0.2}
        wireframe
        transparent
        opacity={0.6}
      />
    </mesh>
  );
}

// ---------------------------------------------------------------------------
// CharacterMesh — outer shell with Suspense boundary
// ---------------------------------------------------------------------------

export default function CharacterMesh() {
  const meshUrl = useCharacterAssetStore((s) => s.meshUrl);
  const analyserNode = useCharacterAssetStore((s) => s.analyserNode);

  if (!meshUrl) return null;

  return (
    <Suspense fallback={<PlaceholderCharacter />}>
      <CharacterMeshInner url={meshUrl} hasAnalyser={analyserNode !== null} />
    </Suspense>
  );
}

// ---------------------------------------------------------------------------
// CharacterMeshInner — actual model + rigging loop
// ---------------------------------------------------------------------------

function CharacterMeshInner({
  url,
  hasAnalyser,
}: {
  url: string;
  hasAnalyser: boolean;
}) {
  // ── Load via drei cache ────────────────────────────────────────────
  const { scene } = useGLTF(url);

  // Clone so mutation is safe (drei caches the original).
  const cloned = useMemo(() => scene.clone(), [scene]);

  // ── Discover morph targets once ────────────────────────────────────
  const rig = useMemo(() => collectMorphTargets(cloned), [cloned]);

  // ── Pre-allocated target-weight buffer (zero allocation per frame) ─
  const targetWeights = useRef<Float32Array>(new Float32Array(0));

  // ── Cleanup drei cache on unmount / URL change ─────────────────────
  useEffect(() => {
    return () => {
      useGLTF.clear(url);
    };
  }, [url]);

  // ── Per-frame rigging loop ─────────────────────────────────────────
  useFrame((_state, delta) => {
    if (!rig) return;

    const { dict, influences } = rig;
    const n = influences.length;
    if (n === 0) return;

    const tw = targetWeights.current;
    if (tw.length !== n) {
      targetWeights.current = new Float32Array(n);
    }
    const weights = targetWeights.current;
    weights.fill(0);

    // Read store state atomically (no hook subscription → no re-render).
    const store = useCharacterAssetStore.getState();
    const cues = store.mouthCues;

    if (cues.length > 0 && hasAnalyser) {
      // ── Mode A: Pre-computed visemes ───────────────────────────────
      const timeMs = store.audioCurrentTime * 1000;
      const viseme = findViseme(cues, timeMs);
      const targets = resolveTargets(viseme, dict);
      for (const t of targets) {
        weights[t.index] = t.weight;
      }
    } else if (hasAnalyser) {
      // ── Mode B: Real-time audio FFT ─────────────────────────────────
      const analyser = store.analyserNode;
      if (analyser) {
        analyser.getByteFrequencyData(freqArray);
        const sampleRate = analyser.context.sampleRate;
        const bands = mapFrequencyBands(freqArray, sampleRate);

        // Map bands to known shape keys (case-insensitive + substring).
        const findIdx = (name: string): number => {
          if (name in dict) return dict[name];
          const lower = name.toLowerCase();
          const key = Object.keys(dict).find((k) => k.toLowerCase() === lower);
          if (key !== undefined) return dict[key];
          const sub = Object.keys(dict).find((k) => k.toLowerCase().includes(lower));
          return sub !== undefined ? dict[sub] : -1;
        };

        const jawIdx = findIdx('jawOpen');
        const smileIdx = findIdx('mouthSmile');
        const funnelIdx = findIdx('mouthFunnel');
        const puckerIdx = findIdx('mouthPucker');
        const eyeBlinkIdx = findIdx('eyeBlinkLeft');

        if (jawIdx >= 0) weights[jawIdx] = bands.low * 0.8;
        if (smileIdx >= 0) weights[smileIdx] = bands.mid * 0.5;
        if (funnelIdx >= 0) weights[funnelIdx] = bands.mid * 0.6;
        if (puckerIdx >= 0) weights[puckerIdx] = bands.low * 0.3;
        if (eyeBlinkIdx >= 0) weights[eyeBlinkIdx] = bands.high * 0.15;
      }
    }
    // else: no data — all weights stay 0 → smooth decay to neutral.

    // ── Single-pass LERP ─────────────────────────────────────────────
    const step = SMOOTH_SPEED * delta;
    for (let i = 0; i < n; i++) {
      influences[i] = lerp(influences[i], weights[i], step);
    }
  });

  // ── Render ─────────────────────────────────────────────────────────
  return <primitive object={cloned} />;
}
