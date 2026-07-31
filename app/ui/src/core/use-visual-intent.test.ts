import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { computeVisualManifest } from './use-visual-intent';
import type { PresenceData } from './use-presence';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makePresence(overrides?: Partial<PresenceData>): PresenceData {
  return {
    systemState: {
      currentStage: 'research',
      operationalStatus: 'processing',
      urgencyIndex: 0.5,
      confidenceScore: 0.7,
    },
    metrics: {
      itemsProcessed: 42,
      itemsRejected: 11,
      itemsAccepted: 31,
      activityLogString: '42 papers analyzed | 11 rejected',
      estimatedRemainingSeconds: 120,
    },
    vibe: {
      energy: 0.6,
      focusDensity: 0.7,
      health: 0.9,
    },
    ...overrides,
  };
}

// ---------------------------------------------------------------------------
// Null / disconnected
// ---------------------------------------------------------------------------

describe('computeVisualManifest — null input', () => {
  it('returns idling manifest when presence is null', () => {
    const m = computeVisualManifest(null);
    assert.equal(m.animationIntent[0], 'AMBIENT_REST');
    assert.equal(m.particles.count, 0);
    assert.equal(m.particles.velocity, 0);
    assert.equal(m.particles.size, 0);
    assert.equal(m.color.blinkHz, 0);
    assert.equal(m.terminalText, 'disconnected');
  });
});

// ---------------------------------------------------------------------------
// Color vector
// ---------------------------------------------------------------------------

describe('computeVisualManifest — color vector', () => {
  it('maps research stage toward electric blue', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 1.0, focusDensity: 1.0, health: 1.0 },
    }));
    // At max intensity, should be very close to pure electric blue.
    assert(m.color.r < 0.1, `expected low red, got ${m.color.r}`);
    assert(m.color.g > 0.4, `expected green ~0.5, got ${m.color.g}`);
    assert(m.color.b > 0.8, `expected high blue, got ${m.color.b}`);
    assert.equal(m.color.blinkHz, 0);
  });

  it('maps scripting stage toward neon purple', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'scripting', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 1.0, focusDensity: 1.0, health: 1.0 },
    }));
    // Purple: high red + high blue, low green.
    assert(m.color.r > 0.5, `expected high red, got ${m.color.r}`);
    assert(m.color.g < 0.3, `expected low green, got ${m.color.g}`);
    assert(m.color.b > 0.3, `expected blue > 0.3, got ${m.color.b}`);
  });

  it('maps generating stage toward burning amber/orange', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'generating', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 1.0, focusDensity: 1.0, health: 1.0 },
    }));
    assert(m.color.r > 0.8, `expected high red, got ${m.color.r}`);
    assert(m.color.g > 0.3, `expected green ~0.55, got ${m.color.g}`);
    assert(m.color.b < 0.1, `expected low blue, got ${m.color.b}`);
  });

  it('blinks amber/red when recovering_from_error', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'recovering_from_error', urgencyIndex: 0.9, confidenceScore: 0.2 },
    }));
    assert(m.color.blinkHz > 0, 'should have non-zero blink frequency');
    assert(m.color.r > 0.8, 'should be reddish/amberish');
  });

  it('does not blink during normal processing', () => {
    const m = computeVisualManifest(makePresence());
    assert.equal(m.color.blinkHz, 0);
  });

  it('does not blink when idle', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'idle', urgencyIndex: 0, confidenceScore: 0.5 },
    }));
    assert.equal(m.color.blinkHz, 0);
  });

  it('interpolates toward neutral at low energy', () => {
    const low = computeVisualManifest(makePresence({
      systemState: { currentStage: 'generating', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 0.05, focusDensity: 0.7, health: 1.0 },
    }));
    const high = computeVisualManifest(makePresence({
      systemState: { currentStage: 'generating', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 1.0, focusDensity: 1.0, health: 1.0 },
    }));
    // Low energy should be closer to neutral (bluer, less orange).
    assert(low.color.r < high.color.r, `low energy red ${low.color.r} should be < high ${high.color.r}`);
    assert(low.color.b > high.color.b, `low energy blue ${low.color.b} should be > high ${high.color.b}`);
  });

  it('uses neutral base when stage is unknown', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'bogus_stage', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
      vibe: { energy: 0.0, focusDensity: 0.0, health: 1.0 },
    }));
    // At zero intensity it should match neutral base.
    assert.equal(m.color.r, 0.15);
    assert.equal(m.color.g, 0.15);
    assert.equal(m.color.b, 0.25);
  });
});

// ---------------------------------------------------------------------------
// Particle manifest
// ---------------------------------------------------------------------------

describe('computeVisualManifest — particle manifest', () => {
  it('scales count with energy', () => {
    const low = computeVisualManifest(makePresence({ vibe: { energy: 0.2, focusDensity: 0.5, health: 1.0 } }));
    const high = computeVisualManifest(makePresence({ vibe: { energy: 1.0, focusDensity: 0.5, health: 1.0 } }));
    assert.equal(low.particles.count, 100);  // 0.2 * 500
    assert.equal(high.particles.count, 500); // 1.0 * 500
  });

  it('velocity increases with energy and urgency', () => {
    const low = computeVisualManifest(makePresence({
      vibe: { energy: 0.0, focusDensity: 0.5, health: 1.0 },
      systemState: { currentStage: 'research', operationalStatus: 'processing', urgencyIndex: 0.0, confidenceScore: 0.5 },
    }));
    const high = computeVisualManifest(makePresence({
      vibe: { energy: 1.0, focusDensity: 0.5, health: 1.0 },
      systemState: { currentStage: 'research', operationalStatus: 'processing', urgencyIndex: 1.0, confidenceScore: 0.5 },
    }));
    assert(low.particles.velocity < high.particles.velocity,
      `low ${low.particles.velocity} should be < high ${high.particles.velocity}`);
  });

  it('size increases with energy', () => {
    const low = computeVisualManifest(makePresence({ vibe: { energy: 0.0, focusDensity: 0.5, health: 1.0 } }));
    const high = computeVisualManifest(makePresence({ vibe: { energy: 1.0, focusDensity: 0.5, health: 1.0 } }));
    assert(low.particles.size < high.particles.size);
  });

  it('zero particles when energy is zero', () => {
    const m = computeVisualManifest(makePresence({
      vibe: { energy: 0.0, focusDensity: 0.5, health: 1.0 },
    }));
    assert.equal(m.particles.count, 0);
  });
});

// ---------------------------------------------------------------------------
// Animation intent
// ---------------------------------------------------------------------------

describe('computeVisualManifest — animation intent', () => {
  it('idle → AMBIENT_REST', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'idle', urgencyIndex: 0, confidenceScore: 0.5 },
    }));
    assert.deepEqual(m.animationIntent, ['AMBIENT_REST']);
  });

  it('recovering_from_error → PANIC_REPAIR', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'recovering_from_error', urgencyIndex: 0.9, confidenceScore: 0.2 },
    }));
    assert.deepEqual(m.animationIntent, ['PANIC_REPAIR']);
  });

  it('processing + research → WALK_TO_TERMINAL + ANALYZE_HOLOGRAM', () => {
    const m = computeVisualManifest(makePresence());
    assert.deepEqual(m.animationIntent, ['WALK_TO_TERMINAL', 'ANALYZE_HOLOGRAM']);
  });

  it('processing + scripting → AIR_WRITING', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'scripting', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
    }));
    assert.deepEqual(m.animationIntent, ['AIR_WRITING']);
  });

  it('processing + other stage → GENERIC_PROCESSING', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'generating', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 },
    }));
    assert.deepEqual(m.animationIntent, ['GENERIC_PROCESSING']);
  });

  it('paused_for_review → STANDBY', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'paused_for_review', urgencyIndex: 0.3, confidenceScore: 0.5 },
    }));
    assert.deepEqual(m.animationIntent, ['STANDBY']);
  });

  it('unknown status → STANDBY', () => {
    const m = computeVisualManifest(makePresence({
      systemState: { currentStage: 'research', operationalStatus: 'alien_mode' as string, urgencyIndex: 0, confidenceScore: 0.5 },
    }));
    assert.deepEqual(m.animationIntent, ['STANDBY']);
  });
});

// ---------------------------------------------------------------------------
// Terminal text
// ---------------------------------------------------------------------------

describe('computeVisualManifest — terminal text', () => {
  it('includes stage and status', () => {
    const m = computeVisualManifest(makePresence());
    assert(m.terminalText.includes('research'));
    assert(m.terminalText.includes('processing'));
  });

  it('formats metrics counters', () => {
    const m = computeVisualManifest(makePresence());
    assert(m.terminalText.includes('42 processed'));
    assert(m.terminalText.includes('11 rejected'));
    assert(m.terminalText.includes('31 accepted'));
  });

  it('includes activity log string', () => {
    const m = computeVisualManifest(makePresence());
    assert(m.terminalText.includes('42 papers analyzed'));
  });

  it('includes eta when positive', () => {
    const m = computeVisualManifest(makePresence());
    assert(m.terminalText.includes('eta: 120s'));
  });

  it('omits eta when zero', () => {
    const m = computeVisualManifest(makePresence({
      metrics: { itemsProcessed: 5, itemsRejected: 0, itemsAccepted: 5, activityLogString: 'done', estimatedRemainingSeconds: 0 },
    }));
    assert(!m.terminalText.includes('eta'));
  });
});

// ---------------------------------------------------------------------------
// Determinism
// ---------------------------------------------------------------------------

describe('computeVisualManifest — determinism', () => {
  it('returns identical output for identical input', () => {
    const input = makePresence();
    const a = computeVisualManifest(input);
    const b = computeVisualManifest(input);
    assert.deepEqual(a, b);
  });

  it('returns different output for different stage', () => {
    const a = computeVisualManifest(makePresence({ systemState: { currentStage: 'research', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 } }));
    const b = computeVisualManifest(makePresence({ systemState: { currentStage: 'scripting', operationalStatus: 'processing', urgencyIndex: 0.5, confidenceScore: 0.7 } }));
    assert.notDeepEqual(a, b);
  });
});

// ---------------------------------------------------------------------------
// Full manifest structure
// ---------------------------------------------------------------------------

describe('computeVisualManifest — structure', () => {
  it('returns all four top-level keys', () => {
    const m = computeVisualManifest(makePresence());
    assert.deepEqual(Object.keys(m).sort(), ['animationIntent', 'color', 'particles', 'terminalText']);
  });

  it('color has r, g, b, blinkHz', () => {
    const m = computeVisualManifest(makePresence());
    assert.equal(typeof m.color.r, 'number');
    assert.equal(typeof m.color.g, 'number');
    assert.equal(typeof m.color.b, 'number');
    assert.equal(typeof m.color.blinkHz, 'number');
  });

  it('particles has count, velocity, size', () => {
    const m = computeVisualManifest(makePresence());
    assert.equal(typeof m.particles.count, 'number');
    assert.equal(typeof m.particles.velocity, 'number');
    assert.equal(typeof m.particles.size, 'number');
  });

  it('animationIntent is a non-empty array of strings', () => {
    const m = computeVisualManifest(makePresence());
    assert(Array.isArray(m.animationIntent));
    assert(m.animationIntent.length > 0);
    assert(m.animationIntent.every(s => typeof s === 'string'));
  });

  it('terminalText is a string', () => {
    const m = computeVisualManifest(makePresence());
    assert.equal(typeof m.terminalText, 'string');
  });
});
