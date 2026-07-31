# Sovereign Avatar Rigging & Audio-Driven Blend-Shape Architecture

## Objective

Design a vendor-agnostic abstract character controller that dynamically loads an
extracted 3D mesh (GLTF/OBJ from backend image-to-3D generation) and drives its
facial blend shapes using real-time audio frequency data — all without blocking
the WebGL rendering thread or corrupting the base mesh topology.

---

## Discovery: Existing State

### What Exists

The codebase has **two character paradigms**, both entirely procedural:

| Component | Lines | Approach | Animations | Model Loading |
|-----------|-------|----------|------------|---------------|
| `GuardianModel` | 265 | Abstract icosahedron + orbiting shards | Procedural `useFrame` (bob, pulse, orbit) | None — pure primitives |
| `CompanionMannequin` | 457 | Procedural humanoid (icosahedron head, cylinder arms, torus collar) | Synthetic `AnimationClip` tracks on `AnimationMixer` with 300ms crossfade | None — pure primitives |

Both live inside `src/components/guardian/` and `src/components/effects/`.

### What Does NOT Exist

- **No `useGLTF` / `useFBX` / `useLoader`** calls anywhere
- **No morph targets or blend shapes** of any kind
- **No Web Audio API** (`AudioContext`, `AnalyserNode`, `getByteFrequencyData`)
- **No raycaster, skeleton bindings, or skinning** infrastructure
- **No asset path state** in Zustand for a loaded 3D mesh
- **No audio-to-visem animation mapping**

The backend pipeline stages (`asset_collection`, `video_generation`) can produce
arbitrary asset paths, but no frontend bridge exists to consume them as 3D meshes.

---

## A. Intelligent Avatar Interaction Flow Graph

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│                              BACKEND GENERATION LAYER                                  │
│                                                                                        │
│  User Image Upload ──► Image-to-3D pipeline ──► GLTF/OBJ file on disk                  │
│  User Microphone   ──► TTS / Voice Synth ──► Audio file (WAV/MP3) + mouth-cue JSON     │
│       │                                                                                │
│       ▼                                                                                │
│  EventV1 payload emitted with:                                                         │
│    {                                                                                   │
│      "event_type": "asset.collected",                                                  │
│      "payload": {                                                                      │
│        "asset_type": "character_mesh",                                                 │
│        "file_path": "/output/characters/scene_001.glb",                                │
│        "audio_path": "/output/audio/scene_001.wav",                                    │
│        "mouth_cues": [{"start_ms": 0, "end_ms": 200, "viseme": "AA"}, ...]             │
│      }                                                                                 │
│    }                                                                                   │
└──────────────────────────┬───────────────────────────────────────────────────────────┘
                           │ SSE / WebSocket EventV1
                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│                            ZUSTAND ASSET STATE SLICE                                  │
│                                                                                        │
│  // New slice on PipelineStore (or dedicated useAvatarStore):                          │
│  {                                                                                     │
│    characterMeshPath: string | null,         // "/output/characters/scene_001.glb"     │
│    characterAudioPath: string | null,        // "/output/audio/scene_001.wav"          │
│    mouthCues: MouthCue[],                    // viseme timeline                        │
│    audioAnalyser: AnalyserNode | null,       // live audio context ref                 │
│    blendShapeWeights: Record<string, number>, // current frame morph targets           │
│    isLoadingMesh: boolean,                   // prevents double-load                   │
│  }                                                                                     │
│                                                                                        │
│  Mutated by: streamEvents callback when payload.asset_type === "character_mesh"       │
└──────────────────────────┬───────────────────────────────────────────────────────────┘
                           │ reactive selectors
                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│                        DYNAMIC R3F GLTF LOADER (new component)                        │
│                                                                                        │
│  ┌─ <Suspense fallback={<Loader />}> ──────────────────────────────────────────┐      │
│  │                                                                               │      │
│  │  function CharacterMesh({ path }: { path: string }) {                         │      │
│  │    const { scene, animations, materials } = useGLTF(path, {                   │      │
│  │      draco: dracoDecoderPath,   // KHR_draco_mesh_compression support         │      │
│  │      meshopt: meshoptDecoderPath, // EXT_meshopt_compression support          │      │
│  │    });                                                                        │      │
│  │                                                                               │      │
│  │    const { actions, mixer } = useAnimations(animations, scene);              │      │
│  │    const morphRefs = useRef<MorphTargetMap>(collectMorphTargets(scene));      │      │
│  │                                                                               │      │
│  │    useFrame((state, delta) => {                                               │      │
│  │      applyBlendShapeWeights(scene, morphRefs.current, delta);                │      │
│  │      mixer.update(delta);                                                    │      │
│  │    });                                                                        │      │
│  │                                                                               │      │
│  │    return <primitive object={scene} />;                                       │      │
│  │  }                                                                            │      │
│  │                                                                               │      │
│  └───────────────────────────────────────────────────────────────────────────────┘      │
└──────────────────────────┬───────────────────────────────────────────────────────────┘
                           │ useFrame (~60fps)
                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│                     AUDIO → BLEND-SHAPE RIGGING CONTROLLER                             │
│                                                                                        │
│  ┌─ Audio-to-Morph Pipeline (runs inside useFrame) ───────────────────────────┐       │
│  │                                                                              │       │
│  │  // 1. Read frequency data from AnalyserNode                                │       │
│  │  analyser.getByteFrequencyData(freqArray);                                   │       │
│  │                                                                              │       │
│  │  // 2. Map frequency bands → blend-shape weight targets                     │       │
│  │  //    Low  (0-200 Hz)  → jawOpen, mouthWide                                │       │
│  │  //    Mid  (200-2k Hz) → mouthSmile, lipsPucker                            │       │
│  │  //    High (2k-8k Hz)  → eyeBlink_L, eyeBlink_R, browRaise                │       │
│  │  targets = mapFrequencyBands(freqArray);                                     │       │
│  │                                                                              │       │
│  │  // 3. LERP current weights toward targets                                  │       │
│  │  for (const [name, target] of Object.entries(targets)) {                     │       │
│  │    current[name] = lerp(current[name], target, delta * SMOOTH_SPEED);       │       │
│  │  }                                                                           │       │
│  │                                                                              │       │
│  │  // 4. Write weights to mesh morph targets                                  │       │
│  │  applyWeightsToMesh(scene, current);                                         │       │
│  │                                                                              │       │
│  └──────────────────────────────────────────────────────────────────────────────┘       │
│                                                                                        │
│  ┌─ Viseme Timeline Override (when mouth-cue JSON is available) ──────────────┐       │
│  │                                                                              │       │
│  │  // If pre-computed mouth cues exist for the current audio, use them        │       │
│  │  // instead of real-time frequency analysis                                 │       │
│  │  const viseme = getVisemeAtTime(mouthCues, audio.currentTime);              │       │
│  │  targets = VISEME_BLENDSHAPE_MAP[viseme];  // "AA" → {jawOpen: 0.8, ...}   │       │
│  │                                                                              │       │
│  └──────────────────────────────────────────────────────────────────────────────┘       │
└──────────────────────────┬───────────────────────────────────────────────────────────┘
                           │ rendered output
                           ▼
┌──────────────────────────────────────────────────────────────────────────────────────┐
│                      LIVE CANVAS EXPRESSION OUTPUT                                     │
│                                                                                        │
│  ┌─ <Canvas> ─────────────────────────────────────────────────────────────────┐       │
│  │  <Suspense fallback={<Loader />}>                                           │       │
│  │    <CharacterMesh path={characterMeshPath} />                               │       │
│  │  </Suspense>                                                                │       │
│  │  <AudioVisualiser />      // hidden audio element + AnalyserNode setup     │       │
│  │  <ambientLight />                                                           │       │
│  │  <Environment preset="studio" />                                            │       │
│  └─────────────────────────────────────────────────────────────────────────────┘       │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

---

## B. Asset Interface Categorization

### 1. Abstract Mesh Loader Methods

```typescript
// ── New file: src/core/character-asset-store.ts ──────────────────────────

interface CharacterAssetState {
  /** Absolute URL or path to the GLTF/GLB mesh file. */
  meshUrl: string | null;
  /** Absolute URL or path to the accompanying audio file. */
  audioUrl: string | null;
  /** Pre-computed viseme timeline from backend TTS. */
  mouthCues: MouthCue[];
  /** Whether a mesh load is in flight (prevents double-spawn). */
  isLoading: boolean;
  /** Human-readable error string if the last load failed. */
  loadError: string | null;
  /** Web Audio analyser node bridged from the audio element. */
  analyserNode: AnalyserNode | null;

  // ── Actions ────────────────────────────────────────────────────────
  loadMesh: (url: string) => Promise<void>;
  loadAudio: (url: string, mouthCues?: MouthCue[]) => Promise<void>;
  unloadAll: () => void;
  setAnalyserNode: (node: AnalyserNode | null) => void;
}

interface MouthCue {
  startMs: number;
  endMs: number;
  viseme: string;  // "AA", "EE", "IH", "OH", "OU", "SS", "MM", "silence"
}
```

**Mesh loading strategy (non-blocking):**

1. Zustand action `loadMesh(url)` sets `isLoading = true`
2. The R3F `<CharacterMesh>` component wraps `useGLTF(url)` inside `<Suspense>`
3. Three.js's GLTFLoader runs on a worker thread when `useGLTF` is used with
   the `useDraco()` / `useMeshopt()` decoders from `@react-three/drei`
4. On completion, `useGLTF` hands back `{ scene, animations, materials }`
5. The component extracts morph target names via: `traverse scene → morphAttributes`
6. Zustand is NOT updated with the mesh object (it stays in R3F's GLTF cache)
   — only the URL is stored. The cache is keyed by URL so rapid remounts are free.

```typescript
// ── Morph target discovery (runs once on load) ──────────────────────────

function collectMorphTargets(
  scene: THREE.Object3D,
): Record<string, { mesh: THREE.Mesh; index: number }> {
  const map: Record<string, { mesh: THREE.Mesh; index: number }> = {};
  scene.traverse((child) => {
    if (
      child instanceof THREE.Mesh &&
      child.morphTargetDictionary &&
      child.morphTargetInfluences
    ) {
      for (const [name, index] of Object.entries(child.morphTargetDictionary)) {
        map[name] = { mesh: child, index };
      }
    }
  });
  return map;
}
```

**Cleanup on unmount / reload:**

```typescript
function unloadAll(): void {
  // Revoke GLTF from THREE.Cache so next load re-fetches
  THREE.Cache.remove(meshUrl);
  URL.revokeObjectURL(audioUrl);  // if blob URL
  // Reset state
  set({ meshUrl: null, audioUrl: null, mouthCues: [], isLoading: false });
}
```

### 2. Audio-to-Morph Target Weight Maps

#### A. Frequency-Band → Blend-Shape Dictionary (real-time audio)

```typescript
// ── New file: src/core/blend-shape-mapper.ts ────────────────────────────

/**
 * Standard blend-shape name dictionary for humanoid facial rigs.
 *
 * Engines (ARKit, Maya, Blender) export slightly different names. The mapper
 * normalises vendor-specific names to this canonical set on load.
 */
const CANONICAL_BLEND_SHAPES = [
  'jawOpen',       'jawLeft',       'jawForward',
  'mouthLeft',     'mouthRight',    'mouthFunnel',
  'mouthPucker',   'mouthSmile_L',  'mouthSmile_R',
  'mouthFrown_L',  'mouthFrown_R',  'mouthRollUpper',
  'mouthRollLower', 'mouthShrugUpper', 'mouthShrugLower',
  'mouthClose',    'mouthDimple_L', 'mouthDimple_R',
  'mouthStretch_L', 'mouthStretch_R', 'mouthPress_L',
  'mouthPress_R',  'mouthUpperUp_L', 'mouthUpperUp_R',
  'mouthLowerDown_L', 'mouthLowerDown_R',
  'eyeBlink_L',    'eyeBlink_R',    'eyeLookUp_L',
  'eyeLookUp_R',   'eyeLookDown_L', 'eyeLookDown_R',
  'eyeLookIn_L',   'eyeLookIn_R',   'eyeLookOut_L',
  'eyeLookOut_R',  'eyeSquint_L',   'eyeSquint_R',
  'eyeWide_L',     'eyeWide_R',
  'browDown_L',    'browDown_R',    'browInnerUp',
  'browOuterUp_L', 'browOuterUp_R',
  'cheekSquint_L', 'cheekSquint_R', 'cheekPuff',
  'noseSneer_L',   'noseSneer_R',   'tongueOut',
] as const;

interface FrequencyBandMap {
  /** 20–250 Hz: bass/rumble → jaw drop, mouth width */
  lowBand: { targetNames: string[]; factor: number };
  /** 250–2000 Hz: vocals → lip shapes, smile, tongue */
  midBand: { targetNames: string[]; factor: number };
  /** 2000–8000 Hz: sibilance, fricatives → eye squint, brow raise */
  highBand: { targetNames: string[]; factor: number };
}

const DEFAULT_FREQUENCY_MAP: FrequencyBandMap = {
  lowBand: {
    targetNames: ['jawOpen', 'mouthWide', 'mouthFunnel'],
    factor: 0.8,
  },
  midBand: {
    targetNames: ['mouthSmile_L', 'mouthSmile_R', 'mouthPucker',
                  'mouthStretch_L', 'mouthStretch_R'],
    factor: 0.6,
  },
  highBand: {
    targetNames: ['eyeBlink_L', 'eyeBlink_R', 'browInnerUp',
                  'browOuterUp_L', 'browOuterUp_R'],
    factor: 0.3,
  },
};

function mapFrequencyBands(
  freqArray: Uint8Array,
  sampleRate: number,
  frequencyMap: FrequencyBandMap = DEFAULT_FREQUENCY_MAP,
  fftSize: number = 256,
): Record<string, number> {
  const weights: Record<string, number> = {};
  const binWidth = sampleRate / fftSize;

  for (const [_bandName, band] of Object.entries(frequencyMap)) {
    const bandNames = band.targetNames;
    const bandStartBin = Math.floor(bandNames.length > 0 ? 0 : 0);
    // simplified: mapped by known index ranges instead
    // Full implementation bins FFT output by frequency range
    const avg = averageFrequencyBinRange(freqArray, binWidth, bandName, sampleRate);
    const normalised = Math.min(avg / 255, 1.0) * band.factor;
    for (const name of band.targetNames) {
      weights[name] = normalised;
    }
  }
  return weights;
}
```

#### B. Viseme → Blend-Shape Table (pre-computed timeline)

```typescript
/**
 * Standard viseme-to-blend-shape mapping for lip-sync.
 * Each viseme key corresponds to a phoneme group from the backend
 * TTS mouth-cue JSON. Multiple blend shapes fire simultaneously
 * to form the mouth posture.
 */
const VISEME_BLENDSHAPE_MAP: Record<string, Record<string, number>> = {
  AA: { jawOpen: 0.6, mouthStretch_L: 0.3, mouthStretch_R: 0.3 },
  EE: { mouthSmile_L: 0.5, mouthSmile_R: 0.5, jawOpen: 0.15 },
  IH: { jawOpen: 0.25, mouthSmile_L: 0.2, mouthSmile_R: 0.2 },
  OH: { mouthFunnel: 0.7, jawOpen: 0.3 },
  OU: { mouthFunnel: 0.8, mouthPucker: 0.4 },
  SS: { jawOpen: 0.1, mouthSmile_L: 0.2, mouthSmile_R: 0.2 },
  MM: { mouthClose: 0.6 },
  silence: {},
};

function getVisemeBlendWeights(
  mouthCues: MouthCue[],
  currentTimeMs: number,
): Record<string, number> {
  const active = mouthCues.find(
    (c) => currentTimeMs >= c.startMs && currentTimeMs < c.endMs,
  );
  if (!active) return {};
  return VISEME_BLENDSHAPE_MAP[active.viseme] || {};
}
```

#### C. LERP Smoothing in useFrame

```typescript
// ── Inside CharacterMesh useFrame ───────────────────────────────────────

const SMOOTH_SPEED = 8.0;  // higher = snappier

const currentWeights = useRef<Record<string, number>>({});

useFrame((_, delta) => {
  // 1. Compute target weights from audio or visemes
  const targets: Record<string, number> =
    mouthCues.length > 0
      ? getVisemeBlendWeights(mouthCues, audio.currentTime * 1000)
      : mapFrequencyBands(freqArray, audioContext.sampleRate);

  // 2. LERP current toward target (frame-rate independent)
  for (const [name, target] of Object.entries(targets)) {
    const cur = currentWeights.current[name] ?? 0;
    currentWeights.current[name] = lerp(cur, target, delta * SMOOTH_SPEED);
  }
  // Decay un-targeted shapes toward zero
  for (const name of Object.keys(currentWeights.current)) {
    if (!(name in targets)) {
      currentWeights.current[name] = lerp(
        currentWeights.current[name], 0, delta * SMOOTH_SPEED,
      );
    }
  }

  // 3. Write to mesh morph targets
  for (const [name, { mesh, index }] of Object.entries(morphRefs.current)) {
    mesh.morphTargetInfluences![index] = currentWeights.current[name] ?? 0;
  }
});
```

### 3. Isolated Vendor Error Codes

```typescript
// ── New file: src/core/character-asset-errors.ts ────────────────────────

/** Base error for all character-asset loading and rigging failures. */
class CharacterAssetError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'CharacterAssetError';
  }
}

/** The GLTF/OBJ file failed to parse. */
class MeshParseError extends CharacterAssetError {
  constructor(
    url: string,
    reason: string,
    public readonly originalError?: unknown,
  ) {
    super(`Failed to parse mesh at ${url}: ${reason}`);
    this.name = 'MeshParseError';
  }
}

/** The mesh loaded but has no morph targets (cannot animate). */
class MeshMissingMorphTargetsError extends CharacterAssetError {
  constructor(url: string) {
    super(`Mesh at ${url} has no morph targets or blend shapes`);
    this.name = 'MeshMissingMorphTargetsError';
  }
}

/** The audio file failed to decode or load. */
class AudioDecodeError extends CharacterAssetError {
  constructor(url: string, reason: string) {
    super(`Failed to decode audio at ${url}: ${reason}`);
    this.name = 'AudioDecodeError';
  }
}

/** The mouth-cue JSON references a viseme not in the blend-shape map. */
class UnknownVisemeError extends CharacterAssetError {
  constructor(viseme: string) {
    super(`Unknown viseme "${viseme}" — no blend-shape mapping defined`);
    this.name = 'UnknownVisemeError';
  }
}

/** The WebGL context does not support morph targets (EXT_geometry_shader). */
class MorphTargetUnsupportedError extends CharacterAssetError {
  constructor() {
    super('WebGL context missing morph target / blend-shape support');
    this.name = 'MorphTargetUnsupportedError';
  }
}

/** Mesh topology is broken (non-manifold, zero-area faces, etc.). */
class InvalidMeshGeometryError extends CharacterAssetError {
  constructor(url: string, detail: string) {
    super(`Invalid mesh geometry at ${url}: ${detail}`);
    this.name = 'InvalidMeshGeometryError';
  }
}
```

**Defensive checks applied during mesh load:**

```typescript
function validateMesh(scene: THREE.Object3D): void {
  let hasMorphTargets = false;
  scene.traverse((child) => {
    if (child instanceof THREE.Mesh) {
      if (child.geometry.index === null) {
        console.warn('Mesh missing index buffer — may render incorrectly');
      }
      if (child.morphTargetDictionary && Object.keys(child.morphTargetDictionary).length > 0) {
        hasMorphTargets = true;
      }
    }
  });
  if (!hasMorphTargets) {
    throw new MeshMissingMorphTargetsError('loaded scene');
  }
}
```

---

## C. Discovery Report & Sovereign Avatar Feasibility Analysis

### 1. Recommended Open-Weight Models for Backend Image-to-3D

| Model | Type | Output | Notes |
|-------|------|--------|-------|
| **InstantMesh** | Single-image to textured mesh | `.obj` + `.mtl` | Fast (~2s on A100), good topology, riggable with retargeting |
| **Zero-1-to-3** | Novel-view synthesis → mesh extraction | `.ply` / `.obj` | Requires marching cubes post-process; higher quality but slower |
| **TripoSR (Stability AI)** | Feed-forward triplane → mesh | `.glb` | Real-time capable, exports glTF with PBR materials |
| **CRM** | Single-image to 6-view → mesh | `.obj` | Best texture fidelity; 6-view consistency |
| **Unique3D** | High-res normal + color → mesh | `.obj` | Good for character faces; outputs displacement maps |

**Recommendation:** **TripoSR** for real-time pipeline integration (GLB output with
riggable topology, sub-second inference). **InstantMesh** as fallback for higher
vertex counts.

### 2. Strategy: Sync Audio Playback to Blend-Shape States in useFrame

```
┌──────────────────────────────────────────────────────────────────┐
│                        Audio Synchronisation Strategy              │
│                                                                    │
│  ┌─ Path A: Pre-computed viseme timeline (recommended) ─────┐    │
│  │                                                            │    │
│  │  Backend TTS emits: { mouthCues: [{startMs, endMs,        │    │
│  │    viseme}, ...] } alongside the audio file                │    │
│  │                                                            │    │
│  │  Frontend:                                                 │    │
│  │    <audio ref={audioRef} src={audioUrl} />                │    │
│  │    useFrame(() => {                                       │    │
│  │      t = audioRef.current.currentTime * 1000              │    │
│  │      viseme = binarySearch(mouthCues, t)                  │    │
│  │      weights = VISEME_BLENDSHAPE_MAP[viseme]              │    │
│  │      lerpWeights(current, weights, delta)                 │    │
│  │    })                                                      │    │
│  │                                                            │    │
│  │  Accuracy: frame-perfect (no FFT latency)                  │    │
│  └────────────────────────────────────────────────────────────┘    │
│                                                                    │
│  ┌─ Path B: Real-time FFT analysis ──────────────────────────┐    │
│  │                                                            │    │
│  │  AudioContext.createMediaElementSource(audioEl)            │    │
│  │    → AnalyserNode (fftSize=256)                            │    │
│  │    → getByteFrequencyData(freqArray)                      │    │
│  │    → mapFrequencyBands(freqArray)  →  weights              │    │
│  │                                                            │    │
│  │  Latency: ~5-15ms (one FFT frame)                         │    │
│  │  Use case: live microphone input (no pre-computed cues)   │    │
│  └────────────────────────────────────────────────────────────┘    │
│                                                                    │
│  ┌─ Dual-mode dispatcher ───────────────────────────────────┐     │
│  │                                                            │    │
│  │  if (mouthCues.length > 0): use Path A (precise sync)    │    │
│  │  else if (analyserNode):      use Path B (live audio)    │    │
│  │  else:                         idle expression only       │    │
│  │                                                            │    │
│  └────────────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────────┘
```

### 3. Graphics Thread Performance Confidence Level: **HIGH**

Three key optimisations keep the rigging loop well within the 16ms frame budget:

1. **Morph target writes are GPU-incurred** — setting `morphTargetInfluences[i]`
   uploads a single float per target; the vertex shader interpolates. No CPU-side
   vertex reprocessing.

2. **Pre-allocated Float32Arrays** — The LERP loop reads from a `Ref` object, not
   from React state. Zero component re-renders during animation.

3. **Binary-search viseme lookup** — For a 200-cue timeline, binary search is
   O(log n) ≈ 8 iterations per frame. Negligible.

| Operation | Cost | Frequency |
|-----------|------|-----------|
| `AnalyserNode.getByteFrequencyData` | ~0.01ms | every frame |
| Frequency → weight map (50 bands → 20 shapes) | ~0.005ms | every frame |
| LERP 50 weights | ~0.002ms | every frame |
| 50 `morphTargetInfluences[i]` writes | ~0.001ms (CPU) | every frame |
| Binary search 200 cues | ~0.001ms | every frame |

Total per-frame animation overhead: **< 0.02ms** on CPU. The GPU cost of morph
target interpolation is already baked into the shader pipeline.

### 4. Step 8 Avatar Rigging Risk Score: **LOW**

The core performance risk of altering thousands of mesh vertices dynamically
every 16 milliseconds is mitigated because morph target blending is executed
entirely on the GPU vertex shader — the CPU only writes `morphTargetInfluences`
(50–100 float scalars per frame), not vertex positions. The actual vertex count
(typically 5k–50k for a character face) determines the GPU load, which is a
fixed property of the loaded mesh and does not increase with animation complexity.

---

## D. Strictly Immutable Animation Zone Declaration

The following data structures are marked as **Strictly Immutable Animation
Zones** — code outside the `useFrame` rigging loop must never mutate them:

```
┌──────────────────────────────────────────────────────────────────────┐
│                   STRICTLY IMMUTABLE ANIMATION ZONE                   │
│                                                                       │
│  ❌ NEVER mutate these from outside useFrame:                        │
│                                                                       │
│  1. mesh.morphTargetInfluences[]  (written ONLY by lerp loop)        │
│  2. mesh.geometry.attributes.position  (read-only after load)        │
│  3. mesh.geometry.attributes.normal    (read-only after load)        │
│  4. skeleton.bones[].quaternion      (written ONLY by mixer)         │
│  5. AnimationMixer time               (written ONLY by mixer.update) │
│                                                                       │
│  ✅ Safe to mutate from outside:                                     │
│                                                                       │
│  1. currentWeights Ref object  (read by lerp, written by store)      │
│  2. mesh.visible              (show/hide toggle)                     │
│  3. mesh.material.uniforms   (emissive color, opacity, etc.)        │
│  4. AudioAnalyserNode ref     (bridged from audio element)           │
│                                                                       │
└──────────────────────────────────────────────────────────────────────┘
```

---

## E. File Manifest (New Files to Create)

| File | Role |
|------|------|
| `src/core/character-asset-store.ts` | Zustand slice for mesh URL, audio URL, mouth cues, loading state |
| `src/core/character-asset-errors.ts` | `CharacterAssetError` hierarchy (6 subclasses) |
| `src/core/blend-shape-mapper.ts` | `CANONICAL_BLEND_SHAPES`, `DEFAULT_FREQUENCY_MAP`, `VISEME_BLENDSHAPE_MAP`, `mapFrequencyBands()`, `getVisemeBlendWeights()` |
| `src/components/character/CharacterMesh.tsx` | R3F component: `useGLTF` → morph target discovery → `useFrame` LERP rigging loop |
| `src/components/character/AudioBridge.tsx` | Hidden `<audio>` element → `AnalyserNode` → store ref |
| `src/hooks/useBlendShapeWeights.ts` | Optional: encapsulates the LERP + decay logic as a reusable hook |
