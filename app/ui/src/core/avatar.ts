// ---------------------------------------------------------------------------
// Avatar state contracts — mirror of app/pipeline/avatar_state.py
// ---------------------------------------------------------------------------

/** High-level animation loop driving the avatar's rig. */
export type AvatarAnimationState =
  | 'idle_ambient'
  | 'deep_thinking'
  | 'crafting_assets'
  | 'rendering_charging'
  | 'system_critical'
  | 'celebrating';

/** Diegetic environment rendered behind the avatar. */
export type AvatarRoom =
  | 'control_room'
  | 'lab'
  | 'hover_timeline'
  | 'sat_station';

/** Immutable snapshot of the avatar's visual presentation layer. */
export interface AvatarVisualState {
  currentAnimationState: AvatarAnimationState;
  /** Value in [-1.0, 1.0]. */
  emotionalValence: number;
  processingSubtask: string;
  targetEnvironmentRoom: AvatarRoom;
}

/** Complete speech segment with lip-sync timing data. */
export interface AvatarSpeechPayload {
  /** Null when the audio stream is not yet available (TTS in-flight). */
  audioStreamUrlOrPath: string | null;
  textTranscript: string;
  durationMs: number;
  /** Per-phoneme or per-frame timestamps (seconds) for mouth-cue playback. */
  mouthCueTimestamps: number[];
}

// ---------------------------------------------------------------------------
// Envelope types for WebSocket / EventBus delivery
// ---------------------------------------------------------------------------

export interface AvatarVisualStateEnvelope {
  type: 'avatar.visual_state';
  executionId: string;
  timestamp: string; // ISO-8601
  payload: AvatarVisualState;
}

export interface AvatarSpeechEnvelope {
  type: 'avatar.speech';
  executionId: string;
  timestamp: string; // ISO-8601
  payload: AvatarSpeechPayload;
}

export type AvatarEvent = AvatarVisualStateEnvelope | AvatarSpeechEnvelope;
