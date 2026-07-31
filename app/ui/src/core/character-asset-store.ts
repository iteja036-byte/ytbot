/**
 * Character Asset Store — Zustand slice for dynamic 3D mesh, audio, and
 * viseme data arriving from the backend via ``asset.collected`` events.
 *
 * This store is the **sole single-writer** for character asset state.
 * Components read via selectors; only the stream callback or direct action
 * calls may invoke ``set()`` here.
 *
 * No Three.js ``<Canvas>``, framer-motion, or layout code exists in this
 * file — it is purely a data-store slice.
 */

import { create } from 'zustand';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export interface MouthCue {
  /** Start time of the viseme in milliseconds relative to audio start. */
  startMs: number;
  /** End time of the viseme in milliseconds. */
  endMs: number;
  /** Viseme label (e.g. ``"AA"``, ``"EE"``, ``"silence"``). */
  viseme: string;
}

export interface CharacterAssetState {
  /** Absolute URL or path to the GLTF/GLB character mesh file. */
  meshUrl: string | null;
  /** Absolute URL or path to the accompanying audio file. */
  audioUrl: string | null;
  /** Pre-computed viseme timeline from the backend TTS stage. */
  mouthCues: MouthCue[];
  /**
   * Whether a mesh load is currently in-flight.
   * Prevents double-spawn when duplicate ``asset.collected`` events arrive.
   */
  isLoading: boolean;
  /** Human-readable error string if the last load or decode failed. */
  loadError: string | null;
  /**
   * Opaque reference to the Web Audio ``AnalyserNode`` bridged from the
   * hidden ``<audio>`` element. Populated by ``AudioBridge`` on mount.
   */
  analyserNode: AnalyserNode | null;
  /**
   * Mirrors ``HTMLAudioElement.currentTime`` in seconds.
   * Updated by AudioBridge via a ``timeupdate`` listener so the rigging
   * loop can binary-search the viseme timeline without owning a DOM ref.
   */
  audioCurrentTime: number;

  // ── Actions ────────────────────────────────────────────────────────

  /**
   * Register a mesh URL for dynamic loading.
   *
   * Sets ``isLoading = true`` and clears any previous error. If the
   * **same** URL is already loaded an idempotent no-op is returned to
   * prevent duplicate asset spawning.
   */
  loadMesh: (url: string) => void;

  /**
   * Register an audio URL and its optional viseme timeline.
   *
   * Clears any previous audio state before populating.
   */
  loadAudio: (url: string, mouthCues?: MouthCue[]) => void;

  /**
   * Full cleanup: evicts the cached mesh from ``THREE.Cache`` (if
   * available), then resets all pointers to ``null``. Call on pipeline
   * reset or when the user discards the current character.
   */
  unloadAll: () => void;

  /**
   * Bridge the Web Audio ``AnalyserNode`` from the rendering layer.
   * Called by ``AudioBridge`` once the hidden ``<audio>`` element is
   * connected to an ``AudioContext``.
   */
  setAnalyserNode: (node: AnalyserNode | null) => void;

  /**
   * Mirror the hidden audio element's playback position.
   * Written by AudioBridge's ``timeupdate`` handler, read by
   * CharacterMesh for viseme timeline look-up.
   */
  setAudioCurrentTime: (time: number) => void;
}

// ---------------------------------------------------------------------------
// Store implementation
// ---------------------------------------------------------------------------

type AssetDataState = Pick<
  CharacterAssetState,
  'meshUrl' | 'audioUrl' | 'mouthCues' | 'isLoading' | 'loadError' | 'analyserNode' | 'audioCurrentTime'
>;

function createInitialDataState(): AssetDataState {
  return {
    meshUrl: null,
    audioUrl: null,
    mouthCues: [],
    isLoading: false,
    loadError: null,
    analyserNode: null,
    audioCurrentTime: 0,
  };
}

export const useCharacterAssetStore = create<CharacterAssetState>(
  (set, get) => ({
    ...createInitialDataState(),

    loadMesh: (url: string) => {
      const state = get();
      // Idempotency guard: same URL already loaded or loading → skip.
      if (state.meshUrl === url && !state.isLoading) return;
      set({
        meshUrl: url,
        isLoading: true,
        loadError: null,
      });
    },

    loadAudio: (url: string, mouthCues: MouthCue[] = []) => {
      set({
        audioUrl: url,
        mouthCues,
      });
    },

    unloadAll: () => {
      const { meshUrl } = get();

      // Evict the cached GLTF from Three.js's internal cache so the
      // next load with the same URL triggers a fresh fetch + decode.
      // THREE may not be available in test / SSR environments — guard.
      if (meshUrl && typeof window !== 'undefined') {
        try {
          import('three').then((THREE) => {
            if (THREE.Cache) THREE.Cache.remove(meshUrl);
          });
        } catch {
          // skip cache eviction — three not in scope
        }
      }

      set({
        ...createInitialDataState(),
      });
    },

    setAnalyserNode: (node: AnalyserNode | null) => {
      set({ analyserNode: node });
    },

    setAudioCurrentTime: (time: number) => {
      set({ audioCurrentTime: time });
    },
  }),
);

// ---------------------------------------------------------------------------
// Stream event interceptor
// ---------------------------------------------------------------------------

/**
 * Call this from within the ``streamEvents`` callback when an EventV1
 * arrives with ``event_type === "asset.collected"``.
 *
 * It reads the payload for character-mesh fields and dispatches the
 * appropriate store actions, preventing duplicate asset spawning via
 * the ``loadMesh`` idempotency guard.
 *
 * Usage inside ``store.ts`` streamEvents callback:
 *
 * .. code-block: ts
 *
 *    import { handleAssetCollectedEvent } from './character-asset-store';
 *
 *    // inside the event switch, BEFORE the switch or as a case:
 *    if (event.event_type === 'asset.collected') {
 *      handleAssetCollectedEvent(event);
 *    }
 */
export function handleAssetCollectedEvent(event: {
  payload?: Record<string, unknown>;
}): void {
  const payload = event.payload || {};
  if (payload.asset_type !== 'character_mesh') return;

  const store = useCharacterAssetStore.getState();

  const meshUrl = payload.file_path as string | undefined;
  const audioUrl = payload.audio_path as string | undefined;
  const rawCues = payload.mouth_cues as
    | Array<{ start_ms?: number; end_ms?: number; viseme?: string }>
    | undefined;

  if (meshUrl) {
    store.loadMesh(meshUrl);
  }

  if (audioUrl) {
    const mouthCues: MouthCue[] = (rawCues || []).map((c) => ({
      startMs: c.start_ms ?? 0,
      endMs: c.end_ms ?? 0,
      viseme: c.viseme ?? 'silence',
    }));
    store.loadAudio(audioUrl, mouthCues);
  }
}
