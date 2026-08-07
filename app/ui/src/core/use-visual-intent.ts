// ---------------------------------------------------------------------------
// useVisualIntent — deterministic PresenceData → VisualManifest mapper
//
// Pure computation layer that transforms raw presence telemetry into a
// renderer-agnostic VisualManifest.  The same data always produces the same
// manifest — no timers, no randomness, no side-effects.
//
// Architecture
// ------------
// computeVisualManifest (pure function)
//   └─ consumed by Three.js / canvas render loop
// useVisualIntent (React hook)
//   └─ memoized wrapper for component consumers
// ---------------------------------------------------------------------------

import { useMemo } from 'react';
import { lerp, clamp } from '../lib/utils';
import type { PresenceData } from './use-presence';

// ---------------------------------------------------------------------------
// Exported types
// ---------------------------------------------------------------------------

/** Normalised [r, g, b] triplet with a blink rate hint. */
export interface ColorVector {
  r: number;
  g: number;
  b: number;
  /** 0 = solid; >0 = renderer should blink at this frequency (Hz). */
  blinkHz: number;
}

/** Numeric multipliers for particle-system tuning. */
export interface ParticleManifest {
  count: number;
  velocity: number;
  size: number;
}

/** Complete renderer-agnostic visual state derived from presence telemetry. */
export interface VisualManifest {
  color: ColorVector;
  particles: ParticleManifest;
  /** Ordered list of animation intents the avatar rig should play. */
  animationIntent: string[];
  /** Human-readable terminal readout for dashboard overlays. */
  terminalText: string;
}

// ---------------------------------------------------------------------------
// Internal types
// ---------------------------------------------------------------------------

interface ColorTriple {
  r: number;
  g: number;
  b: number;
}

// ---------------------------------------------------------------------------
// Color palette
// ---------------------------------------------------------------------------

const NEUTRAL_BASE: ColorTriple = { r: 0.15, g: 0.15, b: 0.25 };

const STAGE_COLORS: Record<string, ColorTriple> = {
  research:   { r: 0.0,  g: 0.50, b: 1.0  },  // electric blue
  planning:   { r: 0.0,  g: 0.70, b: 0.80 },  // cyan
  scripting:  { r: 0.70, g: 0.20, b: 1.0  },  // neon purple
  generating: { r: 1.0,  g: 0.55, b: 0.0  },  // burning amber/orange
  editing:    { r: 0.0,  g: 1.0,  b: 0.40 },  // bright green
  publishing: { r: 0.20, g: 0.80, b: 1.0  },  // sky blue
};

const ERROR_AMBER: ColorTriple = { r: 1.0, g: 0.55, b: 0.0 };
const ERROR_RED: ColorTriple   = { r: 1.0, g: 0.10, b: 0.10 };

// ---------------------------------------------------------------------------
// Particle tuning factors
// ---------------------------------------------------------------------------

const PARTICLE_COUNT_FACTOR = 500;
const PARTICLE_VELOCITY_MAX  = 3.0;
const PARTICLE_SIZE_MAX      = 1.5;
const PARTICLE_FLOOR         = 0.5;

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

function lerpColor(a: ColorTriple, b: ColorTriple, t: number): ColorTriple {
  return {
    r: lerp(a.r, b.r, t),
    g: lerp(a.g, b.g, t),
    b: lerp(a.b, b.b, t),
  };
}

function formatTerminalText(
  stage: string,
  status: string,
  m: { itemsProcessed: number; itemsRejected: number; itemsAccepted: number; activityLogString: string; estimatedRemainingSeconds: number },
): string {
  const lines: string[] = [];
  lines.push(`[${stage}]  status: ${status}`);
  lines.push(`  ${m.itemsProcessed} processed  |  ${m.itemsRejected} rejected  |  ${m.itemsAccepted} accepted`);
  if (m.activityLogString) {
    lines.push(`  ${m.activityLogString}`);
  }
  if (m.estimatedRemainingSeconds > 0) {
    const sec = Math.round(m.estimatedRemainingSeconds);
    lines.push(`  eta: ${sec}s`);
  }
  return lines.join('\n');
}

// ---------------------------------------------------------------------------
// Mapping logic
// ---------------------------------------------------------------------------

function computeColor(
  stage: string,
  status: string,
  energy: number,
  focusDensity: number,
): ColorVector {
  const isRecovering = status === 'recovering_from_error';
  const isIdle = status === 'idle' || status === 'paused_for_review';

  // Pick the target colour.
  let target: ColorTriple;
  if (isRecovering) {
    target = ERROR_AMBER;
  } else if (isIdle) {
    target = NEUTRAL_BASE;
  } else {
    target = STAGE_COLORS[stage] ?? NEUTRAL_BASE;
  }

  // Blend intensity: more energy + focus = more vivid colour.
  const intensity = clamp(energy * (isIdle ? 0.3 : focusDensity * 1.2), 0, 1);

  // During error recovery the base is red (so the blink oscillates red↔amber).
  const base: ColorTriple = isRecovering ? ERROR_RED : NEUTRAL_BASE;
  const blended = lerpColor(base, target, intensity);

  return { ...blended, blinkHz: isRecovering ? 2.5 : 0 };
}

function computeParticles(
  energy: number,
  urgencyIndex: number,
): ParticleManifest {
  const velocityFactor = clamp((energy + urgencyIndex) / 2, 0, 1);

  return {
    count: Math.round(energy * PARTICLE_COUNT_FACTOR),
    velocity: PARTICLE_FLOOR + velocityFactor * (PARTICLE_VELOCITY_MAX - PARTICLE_FLOOR),
    size: PARTICLE_FLOOR + energy * (PARTICLE_SIZE_MAX - PARTICLE_FLOOR),
  };
}

function computeAnimationIntent(
  status: string,
  stage: string,
): string[] {
  switch (status) {
    case 'idle':
      return ['AMBIENT_REST'];
    case 'recovering_from_error':
      return ['PANIC_REPAIR'];
    case 'processing':
      if (stage === 'research') return ['WALK_TO_TERMINAL', 'ANALYZE_HOLOGRAM'];
      if (stage === 'scripting') return ['AIR_WRITING'];
      return ['GENERIC_PROCESSING'];
    default:
      return ['STANDBY'];
  }
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

/**
 * Deterministically derive a VisualManifest from raw presence telemetry.
 *
 * @param presence  The raw data from usePresence(), or null while disconnected.
 *
 * @example
 *   const manifest = computeVisualManifest(currentPresence);
 *   // → { color, particles, animationIntent, terminalText }
 */
export function computeVisualManifest(presence: PresenceData | null | undefined): VisualManifest {
  if (presence == null) {
    return {
      color:        { ...NEUTRAL_BASE, blinkHz: 0 },
      particles:    { count: 0, velocity: 0, size: 0 },
      animationIntent: ['AMBIENT_REST'],
      terminalText: 'disconnected',
    };
  }

  const { systemState, metrics, vibe } = presence;

  return {
    color:           computeColor(systemState.currentStage, systemState.operationalStatus, vibe.energy, vibe.focusDensity),
    particles:       computeParticles(vibe.energy, systemState.urgencyIndex),
    animationIntent: computeAnimationIntent(systemState.operationalStatus, systemState.currentStage),
    terminalText:    formatTerminalText(systemState.currentStage, systemState.operationalStatus, metrics),
  };
}

/**
 * React hook — memoized VisualManifest derived from presence data.
 *
 * @example
 *   const { currentPresence } = usePresence();
 *   const manifest = useVisualIntent(currentPresence);
 *   // → { color, particles, animationIntent, terminalText }
 */
export function useVisualIntent(presence: PresenceData | null): VisualManifest {
  return useMemo(() => computeVisualManifest(presence), [presence]);
}
