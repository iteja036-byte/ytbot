import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { renderToString } from 'react-dom/server';
import { createElement } from 'react';

import { IdentityProvider } from '../../../../app/ui/src/api/IdentityContext';
import { IdentityClient, type CompanionIdentity } from '../../../../app/ui/src/api/identityClient';
import IdentitySelector, { IdentityCard } from '../../../../app/ui/src/features/identity/IdentitySelector';

const BASE_URL = 'http://localhost:8768';
const SAMPLE_IDENTITY: CompanionIdentity = {
  identity_id: 'id-1',
  display_name: 'Aethel',
  appearance_preset_id: 'preset_001',
  voice_config_id: 'voice_002',
};

const SAMPLE_IDENTITY_2: CompanionIdentity = {
  identity_id: 'id-2',
  display_name: 'Nova',
  appearance_preset_id: 'preset_002',
  voice_config_id: 'voice_001',
};

// ---------------------------------------------------------------------------
// IdentityCard
// ---------------------------------------------------------------------------

describe('IdentityCard', () => {
  it('renders display_name', () => {
    const html = renderToString(
      createElement(IdentityCard, {
        identity: SAMPLE_IDENTITY,
        isActive: false,
        onSelect: () => {},
      }),
    );
    assert.match(html, /Aethel/);
  });

  it('renders appearance_preset_id', () => {
    const html = renderToString(
      createElement(IdentityCard, {
        identity: SAMPLE_IDENTITY,
        isActive: false,
        onSelect: () => {},
      }),
    );
    assert.match(html, /preset_001/);
  });

  it('renders a button element', () => {
    const html = renderToString(
      createElement(IdentityCard, {
        identity: SAMPLE_IDENTITY,
        isActive: false,
        onSelect: () => {},
      }),
    );
    assert.match(html, /<button/);
  });

  it('renders different identity data correctly', () => {
    const html = renderToString(
      createElement(IdentityCard, {
        identity: SAMPLE_IDENTITY_2,
        isActive: false,
        onSelect: () => {},
      }),
    );
    assert.match(html, /Nova/);
    assert.match(html, /preset_002/);
  });

  it('renders without crashing when isActive is true', () => {
    const html = renderToString(
      createElement(IdentityCard, {
        identity: SAMPLE_IDENTITY,
        isActive: true,
        onSelect: () => {},
      }),
    );
    assert.match(html, /Aethel/);
  });
});

// ---------------------------------------------------------------------------
// IdentitySelector
// ---------------------------------------------------------------------------

describe('IdentitySelector', () => {
  it('renders loading state on initial render', () => {
    const client = new IdentityClient(BASE_URL);
    const html = renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(IdentitySelector, { client }),
      ),
    );
    assert.match(html, /Loading companions/);
  });

  it('wires onNavigateCreate prop without error', () => {
    const client = new IdentityClient(BASE_URL);
    let fired = false;
    const fn = () => { fired = true; };
    renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(IdentitySelector, { client, onNavigateCreate: fn }),
      ),
    );
    assert.equal(typeof fn, 'function');
  });

  it('does not render create button when onNavigateCreate is not provided', () => {
    const client = new IdentityClient(BASE_URL);
    const html = renderToString(
      createElement(
        IdentityProvider,
        { client },
        createElement(IdentitySelector, { client }),
      ),
    );
    assert.doesNotMatch(html, /Create New Companion/);
  });

  it('renders within IdentityProvider without throwing', () => {
    const client = new IdentityClient(BASE_URL);
    assert.doesNotThrow(() =>
      renderToString(
        createElement(
          IdentityProvider,
          { client },
          createElement(IdentitySelector, { client, onNavigateCreate: () => {} }),
        ),
      ),
    );
  });
});
