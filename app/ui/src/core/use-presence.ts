// ---------------------------------------------------------------------------
// usePresence — real-time PresenceEngine consumer
//
// Architecture
// ------------
// PreseneConnection (standalone class)
//   └─ manages WebSocket lifecycle, reconnection, wire-format parsing
// usePresence (React hook)
//   └─ thin wrapper that creates PresenceConnection and bridges events
//      into React state via useState + useEffect.
//
// The class is exported so it can be tested with node:test without
// requiring a DOM environment (matching the existing codebase pattern).
// ---------------------------------------------------------------------------

import { useEffect, useRef, useState } from 'react';

// ---------------------------------------------------------------------------
// Public types — schema exposed to consuming components
// ---------------------------------------------------------------------------

export interface SystemState {
  currentStage: string;
  operationalStatus: string;
  urgencyIndex: number;
  confidenceScore: number;
}

export interface TelemetryMetrics {
  itemsProcessed: number;
  itemsRejected: number;
  itemsAccepted: number;
  activityLogString: string;
  estimatedRemainingSeconds: number;
}

export interface SystemVibe {
  energy: number;
  focusDensity: number;
  health: number;
}

export interface PresenceData {
  systemState: SystemState;
  metrics: TelemetryMetrics;
  vibe: SystemVibe;
}

export interface UsePresenceReturn {
  currentPresence: PresenceData | null;
  isConnected: boolean;
}

// ---------------------------------------------------------------------------
// Raw wire format — snake_case as sent by the Python backend
// ---------------------------------------------------------------------------

interface CognitiveWire {
  current_stage: string;
  operational_status: string;
  urgency_index: number;
  confidence_score: number;
}

interface MetricsWire {
  items_processed: number;
  items_rejected: number;
  items_accepted: number;
  activity_log_string: string;
  estimated_remaining_seconds: number;
}

interface VibeWire {
  energy: number;
  focus_density: number;
  health: number;
}

interface PresenceStateWire {
  cognitive: CognitiveWire;
  telemetry: MetricsWire;
  vibe: VibeWire;
}

interface PresenceEnvelope {
  type: 'presence.state';
  payload: PresenceStateWire;
  source_event: string;
}

// ---------------------------------------------------------------------------
// Reconnection constants
// ---------------------------------------------------------------------------

const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30_000;
const RECONNECT_JITTER = 0.3;

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

function calculateBackoff(attempt: number): number {
  const exponential = Math.min(
    RECONNECT_BASE_MS * 2 ** attempt,
    RECONNECT_MAX_MS,
  );
  const jitter = exponential * RECONNECT_JITTER * (Math.random() * 2 - 1);
  return Math.round(exponential + jitter);
}

function snakeToCamelEnvelope(raw: PresenceEnvelope): PresenceData {
  const { cognitive, telemetry, vibe } = raw.payload;
  return {
    systemState: {
      currentStage: cognitive.current_stage,
      operationalStatus: cognitive.operational_status,
      urgencyIndex: cognitive.urgency_index,
      confidenceScore: cognitive.confidence_score,
    },
    metrics: {
      itemsProcessed: telemetry.items_processed,
      itemsRejected: telemetry.items_rejected,
      itemsAccepted: telemetry.items_accepted,
      activityLogString: telemetry.activity_log_string,
      estimatedRemainingSeconds: telemetry.estimated_remaining_seconds,
    },
    vibe: {
      energy: vibe.energy,
      focusDensity: vibe.focus_density,
      health: vibe.health,
    },
  };
}

// ---------------------------------------------------------------------------
// PresenceConnection — standalone WebSocket manager
// ---------------------------------------------------------------------------

export interface PresenceConnectionCallbacks {
  onConnected: () => void;
  onDisconnected: () => void;
  onPresence: (data: PresenceData) => void;
}

/**
 * Manages a persistent WebSocket connection to the PresenceEngine stream.
 *
 * Designed to be testable without React — all state changes are pushed
 * through the supplied callbacks.
 */
export class PresenceConnection {
  private readonly _url: string;
  private readonly _cb: PresenceConnectionCallbacks;
  private _ws: WebSocket | null = null;
  private _reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private _attempt = 0;
  private _destroyed = false;

  constructor(url: string, callbacks: PresenceConnectionCallbacks) {
    this._url = url;
    this._cb = callbacks;
    this._connect();
  }

  // -----------------------------------------------------------------------
  // Lifecycle
  // -----------------------------------------------------------------------

  /** Tear down the connection and any pending reconnect. */
  destroy(): void {
    this._destroyed = true;

    if (this._reconnectTimer !== null) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }

    this._teardownWs();
  }

  // -----------------------------------------------------------------------
  // Internal
  // -----------------------------------------------------------------------

  private _connect(): void {
    if (this._destroyed) return;

    this._teardownWs();

    let ws: WebSocket;
    try {
      ws = new WebSocket(this._url);
    } catch {
      this._scheduleReconnect();
      return;
    }
    this._ws = ws;

    ws.onopen = () => {
      if (this._destroyed) {
        ws.close();
        return;
      }
      this._attempt = 0;
      this._cb.onConnected();
    };

    ws.onclose = () => {
      this._ws = null;
      if (!this._destroyed) {
        this._cb.onDisconnected();
        this._scheduleReconnect();
      }
    };

    ws.onerror = () => {
      // onclose fires after onerror; reconnection is handled there.
    };

    ws.onmessage = (event: MessageEvent<string>) => {
      if (this._destroyed) return;

      let parsed: unknown;
      try {
        parsed = JSON.parse(event.data);
      } catch {
        return;
      }

      // Respond to server pings.
      if (
        parsed &&
        typeof parsed === 'object' &&
        (parsed as Record<string, unknown>).type === 'ping'
      ) {
        try {
          ws.send(JSON.stringify({ type: 'pong' }));
        } catch {
          // May have closed between checks.
        }
        return;
      }

      // Only process presence.state envelopes.
      const envelope = parsed as PresenceEnvelope;
      if (envelope.type !== 'presence.state' || !envelope.payload) return;

      this._cb.onPresence(snakeToCamelEnvelope(envelope));
    };
  }

  private _teardownWs(): void {
    const prev = this._ws;
    if (prev) {
      prev.onopen = null;
      prev.onclose = null;
      prev.onmessage = null;
      prev.onerror = null;
      if (
        prev.readyState === WebSocket.OPEN ||
        prev.readyState === WebSocket.CONNECTING
      ) {
        prev.close();
      }
      this._ws = null;
    }
  }

  private _scheduleReconnect(): void {
    if (this._destroyed) return;

    if (this._reconnectTimer !== null) {
      clearTimeout(this._reconnectTimer);
    }

    const delay = calculateBackoff(this._attempt);
    this._attempt += 1;

    this._reconnectTimer = setTimeout(() => {
      this._reconnectTimer = null;
      this._connect();
    }, delay);
  }
}

// ---------------------------------------------------------------------------
// React hook
// ---------------------------------------------------------------------------

/**
 * Consume the PresenceEngine's live telemetry stream over WebSocket.
 *
 * @param url  WebSocket endpoint. Defaults to the production backend URL.
 */
export function usePresence(
  url: string = 'ws://localhost:8766/stream/presence',
): UsePresenceReturn {
  const [state, setState] = useState<UsePresenceReturn>({
    currentPresence: null,
    isConnected: false,
  });

  useEffect(() => {
    const conn = new PresenceConnection(url, {
      onConnected: () => {
        setState(prev => ({ ...prev, isConnected: true }));
      },
      onDisconnected: () => {
        setState(prev => ({ ...prev, isConnected: false }));
      },
      onPresence: (data: PresenceData) => {
        setState({ currentPresence: data, isConnected: true });
      },
    });

    return () => {
      conn.destroy();
    };
  }, [url]);

  return state;
}
