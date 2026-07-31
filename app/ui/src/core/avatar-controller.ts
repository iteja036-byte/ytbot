// ---------------------------------------------------------------------------
// AvatarAnimationController — real-time state bridge
//
// Ingests AvatarVisualState / AvatarSpeechPayload packets from the local
// transport layer, throttles them against a display-pacing buffer, and
// exposes flat boolean/numeric triggers for a 2D/2.5D animation engine.
// ---------------------------------------------------------------------------

import type {
  AvatarAnimationState,
  AvatarEvent,
  AvatarRoom,
  AvatarSpeechPayload,
  AvatarVisualState,
} from './avatar';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Flat trigger map consumed by the animation state-machine engine. */
export interface AnimationTriggers {
  // -- One-hot animation state ----------------------------------------------
  isIdleAmbient: boolean;
  isDeepThinking: boolean;
  isCraftingAssets: boolean;
  isRenderingCharging: boolean;
  isSystemCritical: boolean;
  isCelebrating: boolean;

  // -- Continuous values ----------------------------------------------------
  /** Raw valence value from the orchestrator [-1.0, 1.0]. */
  emotionalValence: number;
  /**
   * Normalised lock on the current state: 0 = freshly applied,
   * 1 = minDisplayMs has elapsed and a transition is allowed.
   */
  holdProgress: number;
  /**
   * Instantaneous speaking intensity [0, 1] derived from mouth-cue
   * proximity at the current playback position.
   */
  speakingIntensity: number;
  /** Index into the active speech segment's `mouthCueTimestamps`. */
  mouthCueIndex: number;

  // -- Environment ----------------------------------------------------------
  targetRoom: AvatarRoom;

  // -- Speech state ---------------------------------------------------------
  isSpeaking: boolean;
  currentSubtask: string;
  /** Human-readable transcript of the currently playing speech segment. */
  currentTranscript: string;
}

/** Options for constructing an {@link AvatarAnimationController}. */
export interface AvatarAnimationControllerOptions {
  /**
   * Minimum milliseconds an animation state must display before a
   * non-terminal transition is allowed. Default 1500.
   */
  minDisplayMs?: number;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function _makeZeroState(): AnimationTriggers {
  return {
    isIdleAmbient: true,
    isDeepThinking: false,
    isCraftingAssets: false,
    isRenderingCharging: false,
    isSystemCritical: false,
    isCelebrating: false,
    emotionalValence: 0,
    holdProgress: 1,
    speakingIntensity: 0,
    mouthCueIndex: -1,
    targetRoom: 'control_room' as AvatarRoom,
    isSpeaking: false,
    currentSubtask: '',
    currentTranscript: '',
  };
}

function _isTerminalError(state: AvatarVisualState): boolean {
  return (
    state.currentAnimationState === 'system_critical' &&
    state.emotionalValence <= -0.8
  );
}

/**
 * Return the active mouth-cue index for a given playback position.
 *
 * Returns -1 when there is no speech or playback is before the first cue.
 */
function _computeMouthCueIndex(
  timestamps: number[],
  playbackSec: number,
): number {
  if (timestamps.length === 0) return -1;
  if (playbackSec < timestamps[0]!) return -1;
  for (let i = timestamps.length - 1; i >= 0; i--) {
    if (playbackSec >= timestamps[i]!) return i;
  }
  return -1;
}

/**
 * Speaking intensity [0, 1] — exponential falloff from the nearest cue.
 * 200 ms window feels natural for lip-sync.
 */
function _computeSpeakingIntensity(
  timestamps: number[],
  playbackSec: number,
): number {
  if (timestamps.length === 0) return 0;
  let minDist = Infinity;
  for (const t of timestamps) {
    const dist = Math.abs(playbackSec - t);
    if (dist < minDist) minDist = dist;
  }
  if (minDist === Infinity) return 0;
  return Math.max(0, 1 - minDist / 0.2);
}

// ---------------------------------------------------------------------------
// Controller
// ---------------------------------------------------------------------------

export class AvatarAnimationController {
  private readonly _minDisplayMs: number;

  private _stableState: AvatarVisualState | null = null;
  private _pendingState: AvatarVisualState | null = null;
  private _lastTransitionTime: number = 0;

  // Speech pipeline
  private _speechQueue: AvatarSpeechPayload[] = [];
  private _currentSpeech: AvatarSpeechPayload | null = null;
  private _speechStartAbs: number = 0;
  private _speechDurationMs: number = 0;

  // TTS placeholder callbacks
  private _onSpeechStart: ((payload: AvatarSpeechPayload) => void) | null = null;
  private _onSpeechEnd: (() => void) | null = null;

  // Cached triggers — recomputed on every tick()
  private _cachedTriggers: AnimationTriggers = _makeZeroState();

  constructor(options?: AvatarAnimationControllerOptions) {
    this._minDisplayMs = options?.minDisplayMs ?? 1500;
  }

  // -----------------------------------------------------------------------
  // Public API
  // -----------------------------------------------------------------------

  /**
   * Feed an incoming envelope from the transport layer.
   *
   * @param event  The parsed envelope from the WebSocket / IPC channel.
   * @param now    Wall-clock timestamp (ms). Defaults to `performance.now()`.
   *               Pass a deterministic value in tests.
   */
  ingest(event: AvatarEvent, now: number = performance.now()): void {
    if (event.type === 'avatar.visual_state') {
      this._ingestVisualState(event.payload, now);
    } else if (event.type === 'avatar.speech') {
      this._ingestSpeech(event.payload, now);
    }
    this._recomputeTriggers(now);
  }

  /**
   * Return the current set of animation triggers.
   *
   * The triggers are recomputed once per {@link tick} call — it is safe
   * to call this method many times per frame without extra cost.
   */
  get_active_animation_triggers(): AnimationTriggers {
    return this._cachedTriggers;
  }

  /**
   * Advance the controller's internal clocks and recompute triggers.
   *
   * Must be called periodically (e.g. from `requestAnimationFrame`).
   * Resolves pending visual-state transitions, advances the speech
   * playhead, and refreshes the cached trigger snapshot.
   *
   * @param now  Wall-clock timestamp (ms). Defaults to `performance.now()`.
   *             Pass a deterministic value in tests.
   */
  tick(now: number = performance.now()): void {
    this._resolvePendingState(now);
    this._advanceSpeech(now);
    this._recomputeTriggers(now);
  }

  // -----------------------------------------------------------------------
  // TSS / mouth-cue placeholder hooks
  // -----------------------------------------------------------------------

  /**
   * Register a callback invoked when a speech segment begins playback.
   * Use this hook to start an actual audio file or TTS stream.
   */
  onSpeechStart(callback: (payload: AvatarSpeechPayload) => void): void {
    this._onSpeechStart = callback;
  }

  /**
   * Register a callback invoked when a speech segment finishes playback.
   */
  onSpeechEnd(callback: () => void): void {
    this._onSpeechEnd = callback;
  }

  /**
   * Manually trigger speech playback for a payload.
   *
   * Called automatically by `ingest()` when the queue is empty. You may
   * also call this directly to sync with an external audio system.
   */
  speak(payload: AvatarSpeechPayload, now: number = performance.now()): void {
    this._currentSpeech = payload;
    this._speechStartAbs = now;
    this._speechDurationMs = payload.durationMs;
    this._onSpeechStart?.(payload);
    this._recomputeTriggers(now);
  }

  // -----------------------------------------------------------------------
  // Internal — visual state
  // -----------------------------------------------------------------------

  private _ingestVisualState(next: AvatarVisualState, now: number): void {
    if (this._stableState === null) {
      this._applyState(next, now);
      return;
    }

    const elapsed = now - this._lastTransitionTime;

    // Terminal errors bypass the pacing buffer unconditionally.
    if (_isTerminalError(next)) {
      this._applyState(next, now);
      return;
    }

    if (elapsed >= this._minDisplayMs) {
      this._applyState(next, now);
    } else {
      this._pendingState = next;
    }
  }

  private _applyState(state: AvatarVisualState, now: number): void {
    this._stableState = state;
    this._lastTransitionTime = now;
    this._pendingState = null;
  }

  private _resolvePendingState(now: number): void {
    if (!this._pendingState) return;
    if (now - this._lastTransitionTime >= this._minDisplayMs) {
      this._applyState(this._pendingState, now);
    }
  }

  // -----------------------------------------------------------------------
  // Internal — speech / mouth cues
  // -----------------------------------------------------------------------

  private _ingestSpeech(payload: AvatarSpeechPayload, now: number): void {
    if (this._currentSpeech === null) {
      this.speak(payload, now);
    } else {
      this._speechQueue.push(payload);
    }
  }

  private _advanceSpeech(now: number): void {
    if (this._currentSpeech === null) return;

    const elapsedMs = now - this._speechStartAbs;
    if (elapsedMs >= this._speechDurationMs) {
      this._onSpeechEnd?.();
      this._currentSpeech = null;

      // Dequeue next segment.
      const next = this._speechQueue.shift();
      if (next) {
        this.speak(next, now);
      }
    }
  }

  // -----------------------------------------------------------------------
  // Internal — trigger cache
  // -----------------------------------------------------------------------

  private _recomputeTriggers(now: number): void {
    const isSpeaking = this._currentSpeech !== null;

    let mouthCueIndex = -1;
    let speakingIntensity = 0;
    if (this._currentSpeech) {
      const elapsedSec = (now - this._speechStartAbs) / 1000;
      mouthCueIndex = _computeMouthCueIndex(
        this._currentSpeech.mouthCueTimestamps, elapsedSec,
      );
      speakingIntensity = _computeSpeakingIntensity(
        this._currentSpeech.mouthCueTimestamps, elapsedSec,
      );
    }

    if (this._stableState === null) {
      // Visual state not yet available — speech-only snapshot.
      this._cachedTriggers = {
        ..._makeZeroState(),
        isSpeaking,
        speakingIntensity,
        mouthCueIndex,
        currentTranscript: this._currentSpeech?.textTranscript ?? '',
      };
      return;
    }

    const a = this._stableState.currentAnimationState;

    this._cachedTriggers = {
      isIdleAmbient: a === 'idle_ambient',
      isDeepThinking: a === 'deep_thinking',
      isCraftingAssets: a === 'crafting_assets',
      isRenderingCharging: a === 'rendering_charging',
      isSystemCritical: a === 'system_critical',
      isCelebrating: a === 'celebrating',
      emotionalValence: this._stableState.emotionalValence,
      holdProgress: Math.min(
        1, (now - this._lastTransitionTime) / this._minDisplayMs,
      ),
      speakingIntensity,
      mouthCueIndex,
      targetRoom: this._stableState.targetEnvironmentRoom,
      isSpeaking,
      currentSubtask: this._stableState.processingSubtask,
      currentTranscript: this._currentSpeech?.textTranscript ?? '',
    };
  }
}
