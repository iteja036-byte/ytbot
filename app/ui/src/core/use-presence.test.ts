// ---------------------------------------------------------------------------
// PresenceConnection test suite
//
// Tests the standalone class directly with node:test + node:assert/strict,
// matching the existing avatar-controller.test.ts pattern.  No DOM, no
// React test renderer needed — WebSocket is mocked globally.
// ---------------------------------------------------------------------------

import assert from 'node:assert/strict';
import { describe, it, afterEach, beforeEach } from 'node:test';
import {
  PresenceConnection,
  type PresenceConnectionCallbacks,
  type PresenceData,
} from './use-presence';

// ---------------------------------------------------------------------------
// Polyfill CloseEvent — available in browsers but not in Node 18+
// ---------------------------------------------------------------------------

class CloseEventPolyfill extends Event {
  readonly code: number;
  readonly reason: string;
  readonly wasClean: boolean;

  constructor(type: string, init?: { code?: number; reason?: string; wasClean?: boolean }) {
    super(type);
    this.code = init?.code ?? 1000;
    this.reason = init?.reason ?? '';
    this.wasClean = init?.wasClean ?? true;
  }
}

if (typeof globalThis.CloseEvent === 'undefined') {
  (globalThis as Record<string, unknown>).CloseEvent = CloseEventPolyfill;
}

// ---------------------------------------------------------------------------
// Mock WebSocket — replaces globalThis.WebSocket during tests
// ---------------------------------------------------------------------------

let _nextWsId = 0;

class MockWebSocket {
  static instances: MockWebSocket[] = [];

  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readonly CONNECTING = 0;
  readonly OPEN = 1;
  readonly CLOSING = 2;
  readonly CLOSED = 3;

  url: string;
  readyState: number = MockWebSocket.CONNECTING;

  onopen: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent<string>) => void) | null = null;

  readonly _id = _nextWsId++;
  readonly _sent: string[] = [];
  private _closed = false;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  /** Simulate server accepting the connection. */
  _open(): void {
    if (this._closed) return;
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  /** Simulate a server message. */
  _receive(data: string): void {
    if (this._closed) return;
    this.onmessage?.(new MessageEvent('message', { data }));
  }

  /** Simulate a network-initiated close. */
  _close(code = 1006, reason = 'Connection lost'): void {
    if (this._closed) return;
    this._closed = true;
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close', { code, reason }));
  }

  /** Simulate a network error (onclose follows automatically). */
  _error(): void {
    if (this._closed) return;
    this.onerror?.(new Event('error'));
    this._close(1006, 'Connection error');
  }

  send(data: string): void {
    if (this._closed) throw new DOMException('WebSocket is closed');
    this._sent.push(data);
  }

  close(): void {
    if (!this._closed) {
      this._closed = true;
      this.readyState = MockWebSocket.CLOSED;
    }
  }

  static reset(): void {
    MockWebSocket.instances = [];
  }
}

// ---------------------------------------------------------------------------
// Globals for testing
// ---------------------------------------------------------------------------

function installMockWebSocket(): void {
  MockWebSocket.reset();
  (globalThis as Record<string, unknown>).WebSocket = MockWebSocket as never;
}

function uninstallMockWebSocket(): void {
  delete (globalThis as Record<string, unknown>).WebSocket;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function makeEnvelope(
  overrides?: Partial<Record<string, unknown>>,
): string {
  return JSON.stringify({
    type: 'presence.state',
    payload: {
      cognitive: {
        current_stage: 'scripting',
        operational_status: 'processing',
        urgency_index: 0.42,
        confidence_score: 0.85,
      },
      telemetry: {
        items_processed: 14,
        items_rejected: 2,
        items_accepted: 12,
        activity_log_string: 'Drafting voiceover',
        estimated_remaining_seconds: 45.2,
      },
      vibe: {
        energy: 0.72,
        focus_density: 0.64,
        health: 0.95,
      },
    },
    source_event: 'stage.started',
    ...overrides,
  });
}

function makeCallbacks(): PresenceConnectionCallbacks & {
  calls: { connected: number; disconnected: number; presence: PresenceData[] };
} {
  const calls = {
    connected: 0,
    disconnected: 0,
    presence: [] as PresenceData[],
  };
  return {
    calls,
    onConnected: () => {
      calls.connected++;
    },
    onDisconnected: () => {
      calls.disconnected++;
    },
    onPresence: (data: PresenceData) => {
      calls.presence.push(data);
    },
  };
}

function firstWs(): MockWebSocket {
  return MockWebSocket.instances[0]!;
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe('PresenceConnection', () => {
  beforeEach(() => {
    installMockWebSocket();
  });

  afterEach(() => {
    uninstallMockWebSocket();
  });

  /** Deterministic backoff — clamp jitter to zero by fixing Math.random. */
  async function withZeroJitter<T>(fn: () => Promise<T>): Promise<T> {
    const orig = Math.random;
    Math.random = () => 0.5; // produces zero jitter: 0.3 * (2*0.5 - 1) = 0
    try {
      return await fn();
    } finally {
      Math.random = orig;
    }
  }

  // -----------------------------------------------------------------------
  // Connection lifecycle
  // -----------------------------------------------------------------------

  it('calls onConnected when the socket opens', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    firstWs()._open();
    assert.equal(cb.calls.connected, 1);
    conn.destroy();
  });

  it('calls onDisconnected when the socket closes', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    ws._close();
    assert.equal(cb.calls.disconnected, 1);
    conn.destroy();
  });

  it('calls onDisconnected after a network error', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    ws._error();
    assert.equal(cb.calls.disconnected, 1);
    conn.destroy();
  });

  // -----------------------------------------------------------------------
  // Presence parsing
  // -----------------------------------------------------------------------

  it('parses a valid presence.state envelope', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    ws._receive(makeEnvelope());

    assert.equal(cb.calls.presence.length, 1);
    const p = cb.calls.presence[0]!;
    assert.equal(p.systemState.currentStage, 'scripting');
    assert.equal(p.systemState.operationalStatus, 'processing');
    assert.equal(p.systemState.urgencyIndex, 0.42);
    assert.equal(p.systemState.confidenceScore, 0.85);
    assert.equal(p.metrics.itemsProcessed, 14);
    assert.equal(p.metrics.itemsRejected, 2);
    assert.equal(p.metrics.itemsAccepted, 12);
    assert.equal(p.metrics.activityLogString, 'Drafting voiceover');
    assert.equal(p.metrics.estimatedRemainingSeconds, 45.2);
    assert.equal(p.vibe.energy, 0.72);
    assert.equal(p.vibe.focusDensity, 0.64);
    assert.equal(p.vibe.health, 0.95);
    conn.destroy();
  });

  it('delivers multiple presence updates', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();

    ws._receive(makeEnvelope());
    ws._receive(
      makeEnvelope({
        payload: {
          cognitive: {
            current_stage: 'editing',
            operational_status: 'processing',
            urgency_index: 0.3,
            confidence_score: 0.9,
          },
          telemetry: {
            items_processed: 20,
            items_rejected: 3,
            items_accepted: 17,
            activity_log_string: 'Cutting scenes',
            estimated_remaining_seconds: 90,
          },
          vibe: { energy: 0.6, focus_density: 0.8, health: 1.0 },
        },
      }),
    );

    assert.equal(cb.calls.presence.length, 2);
    assert.equal(cb.calls.presence[1]!.systemState.currentStage, 'editing');
    assert.equal(cb.calls.presence[1]!.metrics.itemsProcessed, 20);
    conn.destroy();
  });

  it('ignores non-presence messages', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();

    ws._receive(JSON.stringify({ type: 'connection.established' }));
    ws._receive(JSON.stringify({ type: 'ping' }));
    ws._receive(JSON.stringify({ type: 'presence.state' })); // missing payload
    assert.equal(cb.calls.presence.length, 0);

    // Presence still works after non-presence messages.
    ws._receive(makeEnvelope());
    assert.equal(cb.calls.presence.length, 1);
    conn.destroy();
  });

  it('ignores malformed JSON', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    firstWs()._open();
    firstWs()._receive('not json');
    assert.equal(cb.calls.presence.length, 0);
    conn.destroy();
  });

  it('ignores presence messages with missing payload', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    firstWs()._open();
    firstWs()._receive(JSON.stringify({ type: 'presence.state' }));
    assert.equal(cb.calls.presence.length, 0);
    conn.destroy();
  });

  // -----------------------------------------------------------------------
  // Ping / pong
  // -----------------------------------------------------------------------

  it('responds to server ping with pong', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    ws._receive(JSON.stringify({ type: 'ping' }));

    assert.equal(ws._sent.length, 1);
    assert.equal(ws._sent[0], JSON.stringify({ type: 'pong' }));
    conn.destroy();
  });

  it('does not call onPresence for pings', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    ws._receive(makeEnvelope());
    ws._receive(JSON.stringify({ type: 'ping' }));

    assert.equal(cb.calls.presence.length, 1); // only the envelope
    conn.destroy();
  });

  // -----------------------------------------------------------------------
  // Reconnection
  // -----------------------------------------------------------------------

  it('reconnects after the socket closes', async () => {
    await withZeroJitter(async () => {
      const cb = makeCallbacks();
      const conn = new PresenceConnection('/stream/presence', cb);
      const ws = firstWs();
      ws._open();
      ws._close();

      await new Promise(r => setTimeout(r, 1500));
      assert.equal(MockWebSocket.instances.length, 2);
      const ws2 = MockWebSocket.instances[1]!;
      ws2._open();
      conn.destroy();
    });
  });

  it('reconnects after a network error', async () => {
    await withZeroJitter(async () => {
      const cb = makeCallbacks();
      const conn = new PresenceConnection('/stream/presence', cb);
      firstWs()._open();
      firstWs()._error();

      await new Promise(r => setTimeout(r, 1500));
      assert.equal(MockWebSocket.instances.length, 2);
      conn.destroy();
    });
  });

  it('does not reconnect after destroy', async () => {
    await withZeroJitter(async () => {
      const cb = makeCallbacks();
      const conn = new PresenceConnection('/stream/presence', cb);
      firstWs()._open();
      conn.destroy();
      firstWs()._close();

      await new Promise(r => setTimeout(r, 1500));
      assert.equal(MockWebSocket.instances.length, 1);
    });
  });

  it('clears reconnect timer on destroy', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    firstWs()._close();
    conn.destroy();
    // Should not throw or schedule after destroy.
  });

  // -----------------------------------------------------------------------
  // Cleanup
  // -----------------------------------------------------------------------

  it('closes the socket on destroy', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    ws._open();
    conn.destroy();
    assert.equal(ws.readyState, MockWebSocket.CLOSED);
  });

  it('does not call callbacks after destroy', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);
    const ws = firstWs();
    conn.destroy();
    ws._open(); // Should not trigger onConnected.
    assert.equal(cb.calls.connected, 0);
  });

  // -----------------------------------------------------------------------
  // Edge cases
  // -----------------------------------------------------------------------

  it('handles invalid URL gracefully', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('bad://url', cb);
    // Should not throw; reconnect will be scheduled.
    conn.destroy();
  });

  it('handles rapid close and reconnect cycle', () => {
    const cb = makeCallbacks();
    const conn = new PresenceConnection('/stream/presence', cb);

    // Open, close, schedule reconnect.
    const ws1 = firstWs();
    ws1._open();
    ws1._close();

    // Destroy before the timer fires.
    conn.destroy();
    // No crash.
  });
});
