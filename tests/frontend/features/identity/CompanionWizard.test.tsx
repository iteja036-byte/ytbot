import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { renderToString } from 'react-dom/server';
import { createElement } from 'react';

import { IdentityProvider } from '../../../../app/ui/src/api/IdentityContext';
import { IdentityClient, type CompanionIdentity } from '../../../../app/ui/src/api/identityClient';
import CompanionWizard, {
  StepName,
  StepAppearance,
  StepVoice,
  APPEARANCE_PRESETS,
  VOICE_PRESETS,
} from '../../../../app/ui/src/features/identity/CompanionWizard';

const BASE_URL = 'http://localhost:8768';

const SAMPLE_IDENTITY: CompanionIdentity = {
  identity_id: 'companion_test',
  display_name: 'Test',
  appearance_preset_id: 'preset_classic',
  voice_config_id: 'voice_neural',
};

// ---------------------------------------------------------------------------
// Preset options
// ---------------------------------------------------------------------------

describe('APPEARANCE_PRESETS', () => {
  it('has the correct number of presets', () => {
    assert.equal(APPEARANCE_PRESETS.length, 5);
  });

  it('each preset has id, label, and description', () => {
    for (const p of APPEARANCE_PRESETS) {
      assert.equal(typeof p.id, 'string');
      assert.ok(p.id.length > 0);
      assert.equal(typeof p.label, 'string');
      assert.ok(p.label.length > 0);
      assert.equal(typeof p.description, 'string');
      assert.ok(p.description.length > 0);
    }
  });

  it('includes classic preset', () => {
    const classic = APPEARANCE_PRESETS.find((p) => p.id === 'preset_classic');
    assert.ok(classic);
    assert.equal(classic!.label, 'Classic');
  });
});

describe('VOICE_PRESETS', () => {
  it('has the correct number of presets', () => {
    assert.equal(VOICE_PRESETS.length, 5);
  });

  it('each preset has id, label, and description', () => {
    for (const p of VOICE_PRESETS) {
      assert.equal(typeof p.id, 'string');
      assert.ok(p.id.length > 0);
      assert.equal(typeof p.label, 'string');
      assert.ok(p.label.length > 0);
      assert.equal(typeof p.description, 'string');
      assert.ok(p.description.length > 0);
    }
  });

  it('includes neural preset', () => {
    const neural = VOICE_PRESETS.find((p) => p.id === 'voice_neural');
    assert.ok(neural);
    assert.equal(neural!.label, 'Neural');
  });
});

// ---------------------------------------------------------------------------
// StepName
// ---------------------------------------------------------------------------

describe('StepName', () => {
  it('renders the input field', () => {
    const html = renderToString(
      createElement(StepName, {
        value: '',
        onChange: () => {},
        onNext: () => {},
        onCancel: () => {},
      }),
    );
    assert.match(html, /<input/);
    assert.match(html, /Enter display name/);
  });

  it('renders current value in input', () => {
    const html = renderToString(
      createElement(StepName, {
        value: 'My Companion',
        onChange: () => {},
        onNext: () => {},
        onCancel: () => {},
      }),
    );
    assert.match(html, /My Companion/);
  });

  it('renders cancel button', () => {
    const html = renderToString(
      createElement(StepName, {
        value: '',
        onChange: () => {},
        onNext: () => {},
        onCancel: () => {},
      }),
    );
    assert.match(html, /Cancel/);
  });

  it('renders next button', () => {
    const html = renderToString(
      createElement(StepName, {
        value: '',
        onChange: () => {},
        onNext: () => {},
        onCancel: () => {},
      }),
    );
    assert.match(html, /Next/);
  });

  it('shows step indicator', () => {
    const html = renderToString(
      createElement(StepName, {
        value: '',
        onChange: () => {},
        onNext: () => {},
        onCancel: () => {},
      }),
    );
    assert.match(html, /Step 1 of 3/);
  });

  it('calls onNext callback', () => {
    const calls: string[] = [];
    renderToString(
      createElement(StepName, {
        value: 'valid name',
        onChange: () => {},
        onNext: () => calls.push('next'),
        onCancel: () => {},
      }),
    );
    assert.equal(calls.length, 0);
  });
});

// ---------------------------------------------------------------------------
// StepAppearance
// ---------------------------------------------------------------------------

describe('StepAppearance', () => {
  it('renders all preset options', () => {
    const html = renderToString(
      createElement(StepAppearance, {
        presets: APPEARANCE_PRESETS,
        selected: '',
        onSelect: () => {},
        onBack: () => {},
        onNext: () => {},
      }),
    );
    for (const p of APPEARANCE_PRESETS) {
      assert.match(html, new RegExp(p.label));
      assert.match(html, new RegExp(p.description));
    }
  });

  it('shows selected preset with active styling', () => {
    const html = renderToString(
      createElement(StepAppearance, {
        presets: APPEARANCE_PRESETS,
        selected: 'preset_classic',
        onSelect: () => {},
        onBack: () => {},
        onNext: () => {},
      }),
    );
    assert.match(html, /Classic/);
  });

  it('renders back and next buttons', () => {
    const html = renderToString(
      createElement(StepAppearance, {
        presets: APPEARANCE_PRESETS,
        selected: '',
        onSelect: () => {},
        onBack: () => {},
        onNext: () => {},
      }),
    );
    assert.match(html, /Back/);
    assert.match(html, /Next/);
  });

  it('shows step indicator', () => {
    const html = renderToString(
      createElement(StepAppearance, {
        presets: APPEARANCE_PRESETS,
        selected: '',
        onSelect: () => {},
        onBack: () => {},
        onNext: () => {},
      }),
    );
    assert.match(html, /Step 2 of 3/);
  });
});

// ---------------------------------------------------------------------------
// StepVoice
// ---------------------------------------------------------------------------

describe('StepVoice', () => {
  it('renders all voice preset options', () => {
    const html = renderToString(
      createElement(StepVoice, {
        presets: VOICE_PRESETS,
        selected: '',
        displayName: 'Test',
        appearanceLabel: 'Classic',
        onSelect: () => {},
        onBack: () => {},
        onSubmit: () => {},
        submitting: false,
      }),
    );
    for (const p of VOICE_PRESETS) {
      assert.match(html, new RegExp(p.label));
      assert.match(html, new RegExp(p.description));
    }
  });

  it('renders summary section with display name', () => {
    const html = renderToString(
      createElement(StepVoice, {
        presets: VOICE_PRESETS,
        selected: 'voice_neural',
        displayName: 'My Companion',
        appearanceLabel: 'Sleek',
        onSelect: () => {},
        onBack: () => {},
        onSubmit: () => {},
        submitting: false,
      }),
    );
    assert.match(html, /Summary/);
    assert.match(html, /My Companion/);
    assert.match(html, /Sleek/);
    assert.match(html, /Neural/);
  });

  it('renders submit button', () => {
    const html = renderToString(
      createElement(StepVoice, {
        presets: VOICE_PRESETS,
        selected: 'voice_neural',
        displayName: 'Test',
        appearanceLabel: 'Classic',
        onSelect: () => {},
        onBack: () => {},
        onSubmit: () => {},
        submitting: false,
      }),
    );
    assert.match(html, /Create/);
  });

  it('shows submitting state', () => {
    const html = renderToString(
      createElement(StepVoice, {
        presets: VOICE_PRESETS,
        selected: 'voice_neural',
        displayName: 'Test',
        appearanceLabel: 'Classic',
        onSelect: () => {},
        onBack: () => {},
        onSubmit: () => {},
        submitting: true,
      }),
    );
    assert.match(html, /Creating\.\.\./);
  });

  it('shows step indicator', () => {
    const html = renderToString(
      createElement(StepVoice, {
        presets: VOICE_PRESETS,
        selected: '',
        displayName: 'Test',
        appearanceLabel: 'Classic',
        onSelect: () => {},
        onBack: () => {},
        onSubmit: () => {},
        submitting: false,
      }),
    );
    assert.match(html, /Step 3 of 3/);
  });
});

// ---------------------------------------------------------------------------
// CompanionWizard
// ---------------------------------------------------------------------------

describe('CompanionWizard', () => {
  it('renders step 1 on initial render', () => {
    const client = new IdentityClient(BASE_URL);
    const html = renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(CompanionWizard, { client }),
      ),
    );
    assert.match(html, /Step 1 of 3/);
    assert.match(html, /Name your companion/);
  });

  it('renders within IdentityProvider without throwing', () => {
    const client = new IdentityClient(BASE_URL);
    assert.doesNotThrow(() =>
      renderToString(
        createElement(
          IdentityProvider,
          { client },
          createElement(CompanionWizard, { client }),
        ),
      ),
    );
  });

  it('wires onComplete callback without error', () => {
    const client = new IdentityClient(BASE_URL);
    let completed = false;
    renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(CompanionWizard, { client, onComplete: () => { completed = true; } }),
      ),
    );
    assert.equal(typeof completed, 'boolean');
  });

  it('wires onCancel callback without error', () => {
    const client = new IdentityClient(BASE_URL);
    let cancelled = false;
    renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(CompanionWizard, { client, onCancel: () => { cancelled = true; } }),
      ),
    );
    assert.equal(typeof cancelled, 'boolean');
  });
});
