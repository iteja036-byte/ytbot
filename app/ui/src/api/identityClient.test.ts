// ---------------------------------------------------------------------------
// IdentityClient test suite
// ---------------------------------------------------------------------------

import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  IdentityClient,
  IdentityApiError,
  type CompanionIdentity,
} from './identityClient';

// ---------------------------------------------------------------------------
// Mock fetch factory
// ---------------------------------------------------------------------------

interface RequestLogEntry {
  url: string;
  method: string;
  body?: unknown;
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
    if (init?.body) {
      entry.body = JSON.parse(init.body as string);
    }
    log?.push(entry);

    const body = status === 204 ? null : JSON.stringify(responseBody);
    return new Response(body, {
      status,
      headers: body !== null ? { 'Content-Type': 'application/json' } : undefined,
    });
  };
}

// ---------------------------------------------------------------------------
// Shared fixtures
// ---------------------------------------------------------------------------

const SAMPLE_IDENTITY: CompanionIdentity = {
  identity_id: 'id-1',
  display_name: 'Aethel',
  appearance_preset_id: 'preset_001',
  voice_config_id: 'voice_002',
};

const BASE_URL = 'http://localhost:8767';

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('IdentityClient', () => {
  describe('createIdentity', () => {
    it('returns the created identity on 201', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient(BASE_URL, mockFetch(201, SAMPLE_IDENTITY, log));

      const result = await client.createIdentity({
        identity_id: 'id-1',
        display_name: 'Aethel',
        appearance_preset_id: 'preset_001',
        voice_config_id: 'voice_002',
      });

      assert.equal(result.identity_id, 'id-1');
      assert.equal(result.display_name, 'Aethel');
      assert.equal(log.length, 1);
      assert.equal(log[0].method, 'POST');
      assert.equal(log[0].url, `${BASE_URL}/api/identities`);
      assert.deepEqual(log[0].body, {
        identity_id: 'id-1',
        display_name: 'Aethel',
        appearance_preset_id: 'preset_001',
        voice_config_id: 'voice_002',
      });
    });

    it('throws IdentityApiError on non-2xx', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(409, { detail: 'duplicate' }));

      await assert.rejects(
        () =>
          client.createIdentity({
            identity_id: 'x',
            display_name: 'N',
            appearance_preset_id: 'p',
            voice_config_id: 'v',
          }),
        (err: unknown) =>
          err instanceof IdentityApiError && err.status === 409,
      );
    });
  });

  describe('getIdentity', () => {
    it('returns the identity on 200', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY, log));

      const result = await client.getIdentity('id-1');

      assert(result !== null);
      assert.equal(result.identity_id, 'id-1');
      assert.equal(log.length, 1);
      assert.equal(log[0].method, 'GET');
      assert.equal(log[0].url, `${BASE_URL}/api/identities/id-1`);
    });

    it('returns null on 404', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(404, { detail: 'not found' }));

      const result = await client.getIdentity('nonexistent');
      assert.equal(result, null);
    });

    it('encodes special characters in identity_id', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY, log));

      await client.getIdentity('id with spaces/and?chars');
      assert.match(log[0].url, /%2F/);
      assert.match(log[0].url, /%3F/);
    });
  });

  describe('updateIdentity', () => {
    it('returns the updated identity on 200', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient(BASE_URL, mockFetch(200, SAMPLE_IDENTITY, log));

      const result = await client.updateIdentity('id-1', {
        display_name: 'Updated',
        appearance_preset_id: 'p2',
        voice_config_id: 'v2',
      });

      assert.equal(result.display_name, 'Aethel');
      assert.equal(log.length, 1);
      assert.equal(log[0].method, 'PUT');
      assert.equal(log[0].url, `${BASE_URL}/api/identities/id-1`);
      assert.deepEqual(log[0].body, {
        display_name: 'Updated',
        appearance_preset_id: 'p2',
        voice_config_id: 'v2',
      });
    });

    it('throws on 404', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(404, { detail: 'not found' }));

      await assert.rejects(
        () =>
          client.updateIdentity('ghost', {
            display_name: 'N',
            appearance_preset_id: 'p',
            voice_config_id: 'v',
          }),
        (err: unknown) =>
          err instanceof IdentityApiError && err.status === 404,
      );
    });
  });

  describe('deleteIdentity', () => {
    it('resolves on 204', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient(BASE_URL, mockFetch(204, null, log));

      await client.deleteIdentity('id-1');

      assert.equal(log.length, 1);
      assert.equal(log[0].method, 'DELETE');
      assert.equal(log[0].url, `${BASE_URL}/api/identities/id-1`);
    });

    it('resolves on 204 for missing identity', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(204, null));
      await client.deleteIdentity('nonexistent');
    });

    it('throws on error status', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(500, 'Server Error'));

      await assert.rejects(
        () => client.deleteIdentity('x'),
        (err: unknown) =>
          err instanceof IdentityApiError && err.status === 500,
      );
    });
  });

  describe('listIdentities', () => {
    it('returns an empty array when empty', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(200, []));

      const result = await client.listIdentities();
      assert.deepEqual(result, []);
    });

    it('returns the list from the backend', async () => {
      const log: RequestLogEntry[] = [];
      const identities = [SAMPLE_IDENTITY];
      const client = new IdentityClient(BASE_URL, mockFetch(200, identities, log));

      const result = await client.listIdentities();

      assert.equal(result.length, 1);
      assert.equal(result[0].identity_id, 'id-1');
      assert.equal(log.length, 1);
      assert.equal(log[0].method, 'GET');
      assert.equal(log[0].url, `${BASE_URL}/api/identities`);
    });

    it('throws on error', async () => {
      const client = new IdentityClient(BASE_URL, mockFetch(500, 'Server Error'));

      await assert.rejects(
        () => client.listIdentities(),
        (err: unknown) =>
          err instanceof IdentityApiError && err.status === 500,
      );
    });
  });

  describe('constructor', () => {
    it('strips trailing slashes from baseUrl', async () => {
      const log: RequestLogEntry[] = [];
      const client = new IdentityClient('http://example.com///', mockFetch(200, [], log));

      await client.listIdentities();

      assert.equal(log[0].url, 'http://example.com/api/identities');
    });

    it('uses global fetch when no fetchFn provided', () => {
      const client = new IdentityClient(BASE_URL);
      assert.equal(typeof (client as unknown as Record<string, unknown>).fetch, 'function');
    });
  });

  describe('IdentityApiError', () => {
    it('preserves status and body', () => {
      const err = new IdentityApiError(404, 'Not Found', 'some body');
      assert.equal(err.status, 404);
      assert.equal(err.message, 'Not Found');
      assert.equal(err.body, 'some body');
      assert.equal(err.name, 'IdentityApiError');
    });
  });
});
