/**
 * AudioBridge — Web Audio API bridge between hidden HTML5 <audio> and the
 * character asset store's AnalyserNode pointer.
 *
 * Exclusively handles audio routing and pipeline bridging. No mesh
 * manipulation or rendering code lives here — strict thread separation.
 *
 * Lifespan:
 *   audioUrl (store) ──→ Audio element ──→ AudioContext
 *                                           ├── MediaElementAudioSourceNode
 *                                           ├── AnalyserNode (→ store)
 *                                           └── ctx.destination (audible)
 */

import { useRef, useEffect } from 'react';
import { useCharacterAssetStore } from '../../core/character-asset-store';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const FFT_SIZE = 256;
const FREQUENCY_BIN_COUNT = FFT_SIZE / 2;

/**
 * Pre-allocated singleton Float32Array for frequency data.
 *
 * The blend-shape rig (or any consumer) should import this buffer and pass
 * it to ``AnalyserNode.getFloatFrequencyData()`` inside ``useFrame`` to
 * avoid per-frame GC allocation.
 */
export const freqBuffer = new Float32Array(FREQUENCY_BIN_COUNT);

// ---------------------------------------------------------------------------
// AudioBridge
// ---------------------------------------------------------------------------

export default function AudioBridge() {
  // ---- Store selectors (atomic, no re-render cascade) -----------------
  const audioUrl = useCharacterAssetStore((s) => s.audioUrl);
  const setAnalyserNode = useCharacterAssetStore((s) => s.setAnalyserNode);

  // ---- Persistent refs (mutable, no re-renders) -----------------------
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioContextRef = useRef<AudioContext | null>(null);

  // ---- Web Audio lifecycle --------------------------------------------
  useEffect(() => {
    if (!audioUrl) return;

    // ── Fresh audio element (prevents MediaElementAudioSourceNode reuse error) ──
    const audio = new Audio(audioUrl);
    audio.preload = 'auto';
    audio.crossOrigin = 'anonymous';
    audio.style.display = 'none';
    document.body.appendChild(audio);
    audioRef.current = audio;

    // ── AudioContext + node graph ──────────────────────────────────────
    const ctx = new AudioContext();
    audioContextRef.current = ctx;

    const source = ctx.createMediaElementSource(audio);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = FFT_SIZE;
    analyser.smoothingTimeConstant = 0.8;

    source.connect(analyser);
    analyser.connect(ctx.destination);

    // ── Register with global store ─────────────────────────────────────
    setAnalyserNode(analyser);

    // ── Resume context + start playback ────────────────────────────────
    void ctx.resume().then(() => {
      audio.play().catch(() => {});
    });

    // ── Mirror playback position into store (for viseme timeline look-up) ──
    const onTimeUpdate = () => {
      useCharacterAssetStore.getState().setAudioCurrentTime(audio.currentTime);
    };
    audio.addEventListener('timeupdate', onTimeUpdate);

    // ── Handle natural track end → full teardown ───────────────────────
    const onEnded = () => {
      setAnalyserNode(null);
      void ctx.close();
      audioContextRef.current = null;
    };
    audio.addEventListener('ended', onEnded);

    // ── Cleanup ────────────────────────────────────────────────────────
    return () => {
      audio.removeEventListener('timeupdate', onTimeUpdate);
      audio.removeEventListener('ended', onEnded);
      setAnalyserNode(null);
      audio.pause();
      audio.src = '';
      if (audio.parentNode) audio.parentNode.removeChild(audio);
      audioRef.current = null;
      void ctx.close();
      audioContextRef.current = null;
    };
  }, [audioUrl, setAnalyserNode]);

  // ---- Defensive DOM cleanup on unmount (safety net) ------------------
  useEffect(() => {
    return () => {
      if (audioRef.current?.parentNode) {
        audioRef.current.parentNode.removeChild(audioRef.current);
      }
      audioRef.current = null;
      if (audioContextRef.current) {
        void audioContextRef.current.close();
        audioContextRef.current = null;
      }
      setAnalyserNode(null);
    };
  }, [setAnalyserNode]);

  return null;
}
