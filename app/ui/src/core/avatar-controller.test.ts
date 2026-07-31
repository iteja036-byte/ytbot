// ---------------------------------------------------------------------------
// AvatarAnimationController tests
// ---------------------------------------------------------------------------

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import type { AvatarEvent, AvatarVisualState, AvatarSpeechPayload } from './avatar';
import { AvatarAnimationController } from './avatar-controller';
import type { AnimationTriggers } from './avatar-controller';

// ---------------------------------------------------------------------------
// Factory helpers
// ---------------------------------------------------------------------------

function visualState(
  overrides: Partial<AvatarVisualState> = {},
): AvatarVisualState {
  return {
    currentAnimationState: 'idle_ambient',
    emotionalValence: 0,
    processingSubtask: 'test',
    targetEnvironmentRoom: 'control_room',
    ...overrides,
  };
}

function speechPayload(
  overrides: Partial<AvatarSpeechPayload> = {},
): AvatarSpeechPayload {
  return {
    audioStreamUrlOrPath: '/tmp/test.wav',
    textTranscript: 'Hello world.',
    durationMs: 2000,
    mouthCueTimestamps: [0.0, 0.3, 0.7, 1.2, 1.8],
    ...overrides,
  };
}

function visualEvent(
  overrides: Partial<AvatarVisualState> = {},
): AvatarEvent {
  return {
    type: 'avatar.visual_state',
    executionId: 'test',
    timestamp: new Date().toISOString(),
    payload: visualState(overrides),
  };
}

function speechEvent(
  overrides: Partial<AvatarSpeechPayload> = {},
): AvatarEvent {
  return {
    type: 'avatar.speech',
    executionId: 'test',
    timestamp: new Date().toISOString(),
    payload: speechPayload(overrides),
  };
}

// ---------------------------------------------------------------------------
// State ingestion
// ---------------------------------------------------------------------------

describe('AvatarAnimationController — state ingestion', () => {
  it('applies the first state immediately', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 5000 });
    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);

    const t = ctrl.get_active_animation_triggers();
    assert.equal(t.isDeepThinking, true);
    assert.equal(t.isIdleAmbient, false);
  });

  it('buffers subsequent states within the min-display window', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 5000 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);
    assert.equal(
      ctrl.get_active_animation_triggers().isDeepThinking,
      true,
      'first state applied immediately',
    );

    // Second state arrives 100ms later — well within the 5000ms window.
    ctrl.ingest(visualEvent({ currentAnimationState: 'crafting_assets' }), 100);
    assert.equal(
      ctrl.get_active_animation_triggers().isDeepThinking,
      true,
      'second state is buffered — still showing deep_thinking',
    );
    assert.equal(
      ctrl.get_active_animation_triggers().isCraftingAssets,
      false,
      'crafting_assets not yet visible',
    );
  });

  it('applies buffered state once min-display window elapses', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 100 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);
    ctrl.ingest(visualEvent({ currentAnimationState: 'celebrating' }), 50);

    // Still buffered at t=50 (only 50ms elapsed).
    assert.equal(ctrl.get_active_animation_triggers().isDeepThinking, true);

    // Advance past the window.
    ctrl.tick(200);
    assert.equal(ctrl.get_active_animation_triggers().isCelebrating, true);
    assert.equal(ctrl.get_active_animation_triggers().isDeepThinking, false);
  });

  it('terminal error (system_critical + valence <= -0.8) bypasses buffer', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 5000 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);

    // Terminal error arrives 100ms later (within the window).
    ctrl.ingest(visualEvent({
      currentAnimationState: 'system_critical',
      emotionalValence: -0.9,
    }), 100);

    const t = ctrl.get_active_animation_triggers();
    assert.equal(t.isSystemCritical, true);
    assert.equal(t.isDeepThinking, false);
  });

  it('non-terminal system_critical does NOT bypass buffer', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 5000 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);

    // system_critical but valence = -0.5 (above -0.8 threshold).
    ctrl.ingest(visualEvent({
      currentAnimationState: 'system_critical',
      emotionalValence: -0.5,
    }), 100);

    assert.equal(
      ctrl.get_active_animation_triggers().isDeepThinking,
      true,
      'non-terminal error is buffered',
    );
  });

  it('most recent pending state replaces earlier pending state', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 100 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);
    ctrl.ingest(visualEvent({ currentAnimationState: 'crafting_assets' }), 10);
    ctrl.ingest(visualEvent({ currentAnimationState: 'rendering_charging' }), 20);

    // Only the latest pending state survives.
    ctrl.tick(200);
    assert.equal(ctrl.get_active_animation_triggers().isRenderingCharging, true);
    assert.equal(ctrl.get_active_animation_triggers().isCraftingAssets, false);
  });
});

// ---------------------------------------------------------------------------
// Animation triggers
// ---------------------------------------------------------------------------

describe('AvatarAnimationController — triggers', () => {
  it('returns zero state when no event received', () => {
    const ctrl = new AvatarAnimationController();
    const t = ctrl.get_active_animation_triggers();
    assert.equal(t.isIdleAmbient, true);
    assert.equal(t.emotionalValence, 0);
    assert.equal(t.isSpeaking, false);
  });

  it('encodes one-hot booleans for every state', () => {
    const states: Array<[AvatarVisualState['currentAnimationState'], keyof AnimationTriggers]> = [
      ['idle_ambient', 'isIdleAmbient'],
      ['deep_thinking', 'isDeepThinking'],
      ['crafting_assets', 'isCraftingAssets'],
      ['rendering_charging', 'isRenderingCharging'],
      ['system_critical', 'isSystemCritical'],
      ['celebrating', 'isCelebrating'],
    ];

    for (const [animState, triggerKey] of states) {
      const ctrl = new AvatarAnimationController({ minDisplayMs: 0 });
      ctrl.ingest(visualEvent({ currentAnimationState: animState }), 0);
      const t = ctrl.get_active_animation_triggers();
      assert.equal(t[triggerKey], true, `${animState} → ${triggerKey} true`);
      for (const [_, otherKey] of states) {
        if (otherKey !== triggerKey) {
          assert.equal(t[otherKey], false, `${animState} → ${otherKey} false`);
        }
      }
    }
  });

  it('passes through emotionalValence', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 0 });
    ctrl.ingest(visualEvent({ emotionalValence: -0.65 }), 0);
    assert.equal(ctrl.get_active_animation_triggers().emotionalValence, -0.65);
  });

  it('passes through targetRoom', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 0 });
    ctrl.ingest(visualEvent({ targetEnvironmentRoom: 'sat_station' }), 0);
    assert.equal(ctrl.get_active_animation_triggers().targetRoom, 'sat_station');
  });

  it('holdProgress increases from 0 toward 1', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 200 });

    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);

    // t=0 → holdProgress near 0
    ctrl.tick(0);
    const t0 = ctrl.get_active_animation_triggers();
    assert.ok(t0.holdProgress < 0.5, `holdProgress at t=0: ${t0.holdProgress}`);

    // t=150 → holdProgress around 0.75
    ctrl.tick(150);
    const t1 = ctrl.get_active_animation_triggers();
    assert.ok(t1.holdProgress > 0.5, `holdProgress at t=150: ${t1.holdProgress}`);

    // t=200 → holdProgress caps at 1
    ctrl.tick(200);
    const t2 = ctrl.get_active_animation_triggers();
    assert.equal(t2.holdProgress, 1, 'holdProgress caps at 1');
  });
});

// ---------------------------------------------------------------------------
// Speech pipeline
// ---------------------------------------------------------------------------

describe('AvatarAnimationController — speech', () => {
  it('starts speech immediately when queue is empty', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({ textTranscript: 'First.' }), 0);
    assert.equal(ctrl.get_active_animation_triggers().isSpeaking, true);
    assert.equal(ctrl.get_active_animation_triggers().currentTranscript, 'First.');
  });

  it('queues subsequent speech payloads', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({ textTranscript: 'First.', durationMs: 500 }), 0);
    ctrl.ingest(speechEvent({ textTranscript: 'Second.', durationMs: 500 }), 50);

    assert.equal(
      ctrl.get_active_animation_triggers().currentTranscript,
      'First.',
    );

    // Advance past first speech.
    ctrl.tick(600);
    assert.equal(
      ctrl.get_active_animation_triggers().currentTranscript,
      'Second.',
    );
  });

  it('fires onSpeechStart callback', () => {
    const ctrl = new AvatarAnimationController();
    let started: AvatarSpeechPayload | null = null;
    ctrl.onSpeechStart((p) => { started = p; });

    ctrl.ingest(speechEvent({ textTranscript: 'Hello.' }), 0);

    assert.notEqual(started, null);
    assert.equal(started!.textTranscript, 'Hello.');
  });

  it('fires onSpeechEnd callback', () => {
    const ctrl = new AvatarAnimationController();
    let ended = false;
    ctrl.onSpeechEnd(() => { ended = true; });

    ctrl.ingest(speechEvent({ textTranscript: 'Hi.', durationMs: 100 }), 0);
    ctrl.tick(200);

    assert.equal(ended, true);
    assert.equal(ctrl.get_active_animation_triggers().isSpeaking, false);
  });

  it('transitions from isSpeaking to silent after speech ends', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({ durationMs: 50 }), 0);
    assert.equal(ctrl.get_active_animation_triggers().isSpeaking, true);

    ctrl.tick(100);
    assert.equal(ctrl.get_active_animation_triggers().isSpeaking, false);
  });

  it('mouthCueIndex tracks playback position', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({
      durationMs: 2000,
      mouthCueTimestamps: [0.0, 0.3, 0.7, 1.2],
    }), 0);

    // t=0ms → at cue 0 (0.0 sec)
    ctrl.tick(0);
    assert.equal(ctrl.get_active_animation_triggers().mouthCueIndex, 0);

    // t=500ms → past cue 1 (0.3) but before cue 2 (0.7) → index 1
    ctrl.tick(500);
    assert.equal(ctrl.get_active_animation_triggers().mouthCueIndex, 1);
  });

  it('speakingIntensity spikes near mouth cues', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({
      durationMs: 1000,
      mouthCueTimestamps: [0.0, 0.5],
    }), 0);

    ctrl.tick(0);   // exactly on cue 0 → intensity high
    const onCue = ctrl.get_active_animation_triggers().speakingIntensity;
    assert.ok(onCue > 0.5, `intensity at cue: ${onCue}`);

    ctrl.tick(250); // between cues (0.0 and 0.5) → intensity lower
    const offCue = ctrl.get_active_animation_triggers().speakingIntensity;
    assert.ok(offCue < onCue, `intensity off-cue (${offCue}) < on-cue (${onCue})`);
  });

  it('handles empty mouthCueTimestamps', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({ mouthCueTimestamps: [], durationMs: 500 }), 0);
    ctrl.tick(100);
    assert.equal(ctrl.get_active_animation_triggers().mouthCueIndex, -1);
    assert.equal(ctrl.get_active_animation_triggers().speakingIntensity, 0);
  });
});

// ---------------------------------------------------------------------------
// Edge cases
// ---------------------------------------------------------------------------

describe('AvatarAnimationController — edge cases', () => {
  it('does not crash on 100 rapid consecutive ingest calls', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 50 });
    for (let i = 0; i < 100; i++) {
      ctrl.ingest(visualEvent({
        currentAnimationState: i % 2 === 0 ? 'deep_thinking' : 'crafting_assets',
        processingSubtask: `step ${i}`,
      }), i * 5);
    }
    ctrl.tick(1000);
    const t = ctrl.get_active_animation_triggers();
    assert.ok(t.isDeepThinking || t.isCraftingAssets, 'some state is active');
  });

  it('terminates speech pipeline cleanly after queue drain', () => {
    const ctrl = new AvatarAnimationController();
    ctrl.ingest(speechEvent({ textTranscript: 'A', durationMs: 50 }), 0);
    ctrl.ingest(speechEvent({ textTranscript: 'B', durationMs: 50 }), 10);
    ctrl.ingest(speechEvent({ textTranscript: 'C', durationMs: 50 }), 20);

    // Play through all three.
    ctrl.tick(60);
    assert.equal(ctrl.get_active_animation_triggers().currentTranscript, 'B');
    ctrl.tick(120);
    assert.equal(ctrl.get_active_animation_triggers().currentTranscript, 'C');
    ctrl.tick(200);
    assert.equal(ctrl.get_active_animation_triggers().isSpeaking, false);
  });

  it('ingest order: visual then speech', () => {
    const ctrl = new AvatarAnimationController({ minDisplayMs: 0 });
    ctrl.ingest(visualEvent({ currentAnimationState: 'deep_thinking' }), 0);
    ctrl.ingest(speechEvent({ textTranscript: 'Processing.' }), 0);

    const t = ctrl.get_active_animation_triggers();
    assert.equal(t.isDeepThinking, true);
    assert.equal(t.isSpeaking, true);
    assert.equal(t.currentTranscript, 'Processing.');
  });
});
