import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { renderToString } from 'react-dom/server';
import { createElement } from 'react';

import { IdentityProvider, useIdentity } from './IdentityContext';
import { IdentityClient } from './identityClient';
import type { CompanionIdentity } from './identityClient';

const BASE_URL = 'http://localhost:8767';

const SAMPLE_IDENTITY: CompanionIdentity = {
  identity_id: 'id-1',
  display_name: 'Aethel',
  appearance_preset_id: 'preset_001',
  voice_config_id: 'voice_002',
};

interface RequestLogEntry {
  url: string;
  method: string;
}

function mockFetch(
  status: number,
  responseBody: unknown,
  log?: RequestLogEntry[],
): typeof globalThis.fetch {
  return async (input: RequestInfo | URL, init?: RequestInit) => {
    const entry: RequestLogEntry = {
      url: typeof input === 'string' ? input : input.toString(),
      method: (init?.method ?? 'GET') as string,
    };
    log?.push(entry);
    const body = status === 204 ? null : JSON.stringify(responseBody);
    return new Response(body, {
      status,
      headers: body !== null ? { 'Content-Type': 'application/json' } : undefined,
    });
  };
}

describe('useIdentity', () => {
  it('throws when used outside IdentityProvider', () => {
    function TestComponent() {
      useIdentity();
      return null;
    }
    assert.throws(
      () => renderToString(createElement(TestComponent)),
      /useIdentity must be used within an IdentityProvider/,
    );
  });
});

describe('IdentityProvider', () => {
  it('provides default state with null identity', () => {
    let captured: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      captured = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
        createElement(TestComponent),
      ),
    );
    assert.equal(captured!.identity, null);
    assert.equal(captured!.loading, false);
    assert.equal(captured!.error, null);
  });

  it('provides all expected method functions', () => {
    let captured: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      captured = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
        createElement(TestComponent),
      ),
    );
    assert.equal(typeof captured!.loadIdentity, 'function');
    assert.equal(typeof captured!.setIdentity, 'function');
    assert.equal(typeof captured!.refreshIdentity, 'function');
    assert.equal(typeof captured!.clearIdentity, 'function');
  });

  it('setIdentity can be called during render without throwing', () => {
    function TestComponent() {
      const { setIdentity } = useIdentity();
      setIdentity(SAMPLE_IDENTITY);
      return null;
    }
    assert.doesNotThrow(() =>
      renderToString(
        createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
          createElement(TestComponent),
        ),
      ),
    );
  });

  it('clearIdentity can be called during render without throwing', () => {
    function TestComponent() {
      const { clearIdentity } = useIdentity();
      clearIdentity();
      return null;
    }
    assert.doesNotThrow(() =>
      renderToString(
        createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
          createElement(TestComponent),
        ),
      ),
    );
  });

  it('setIdentity and clearIdentity can be chained without throwing', () => {
    function TestComponent() {
      const { setIdentity, clearIdentity } = useIdentity();
      setIdentity(SAMPLE_IDENTITY);
      clearIdentity();
      return null;
    }
    assert.doesNotThrow(() =>
      renderToString(
        createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
          createElement(TestComponent),
        ),
      ),
    );
  });

  it('loadIdentity calls client.getIdentity with correct id', async () => {
    const log: RequestLogEntry[] = [];
    const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY, log));

    let ctx: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      ctx = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client },
        createElement(TestComponent),
      ),
    );

    await ctx!.loadIdentity('id-1');

    assert.equal(log.length, 1);
    assert.equal(log[0].method, 'GET');
    assert.match(log[0].url, /\/api\/identities\/id-1$/);
  });

  it('loadIdentity with 404 response does not throw', async () => {
    const client = new IdentityClient(BASE_URL, mockFetch(404, { detail: 'not found' }));

    let ctx: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      ctx = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client },
        createElement(TestComponent),
      ),
    );

    await assert.doesNotReject(() => ctx!.loadIdentity('nonexistent'));
  });

  it('loadIdentity with network error does not throw', async () => {
    const failFetch: typeof globalThis.fetch = async () => {
      throw new Error('Network failure');
    };
    const client = new IdentityClient(BASE_URL, failFetch);

    let ctx: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      ctx = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client },
        createElement(TestComponent),
      ),
    );

    await assert.doesNotReject(() => ctx!.loadIdentity('id-1'));
  });

  it('refreshIdentity calls getIdentity with previously loaded id', async () => {
    const log: RequestLogEntry[] = [];
    const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY, log));

    let ctx: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      ctx = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client },
        createElement(TestComponent),
      ),
    );

    await ctx!.loadIdentity('id-1');
    log.length = 0;

    await ctx!.refreshIdentity();

    assert.equal(log.length, 1);
    assert.equal(log[0].method, 'GET');
    assert.match(log[0].url, /\/api\/identities\/id-1$/);
  });

  it('refreshIdentity is noop when no identity loaded', async () => {
    const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY));

    let ctx: ReturnType<typeof useIdentity> | null = null;
    function TestComponent() {
      ctx = useIdentity();
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client },
        createElement(TestComponent),
      ),
    );

    await assert.doesNotReject(() => ctx!.refreshIdentity());
  });

  it('renders children through the provider', () => {
    let captured: string | null = null;
    function TestComponent() {
      captured = 'rendered';
      return null;
    }
    renderToString(
      createElement(IdentityProvider, { client: new IdentityClient(BASE_URL) },
        createElement(TestComponent),
      ),
    );
    assert.equal(captured, 'rendered');
  });
});
