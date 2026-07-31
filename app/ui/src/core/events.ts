// ---------------------------------------------------------------------------
// Pipeline event payload types — mirror of app/pipeline/event_payloads.py
// ---------------------------------------------------------------------------

/** Stage has begun execution. */
export interface StageStartedPayload {
  type: 'stage.started';
  stageName: string;
  expectedDurationMs: number;
  motivationalSeedContext: string;
}

/** Live heartbeat during a long-running stage. */
export interface StageProgressUpdatePayload {
  type: 'stage.progress';
  stageName: string;
  percentComplete: number; // 0–100
  currentSubtaskDescription: string;
}

/** A non-fatal error that triggered a retry. */
export interface StageRecoverableErrorPayload {
  type: 'stage.recoverable_error';
  stageName: string;
  errorMessage: string;
  retryAttemptCount: number;
  backoffSeconds: number;
}

/** A terminal stage failure requiring user intervention. */
export interface StageCriticalFailurePayload {
  type: 'stage.critical_failure';
  stageName: string;
  terminalErrorCode: string;
  userActionRequired: string;
}

/** Stage finished successfully. */
export interface StageCompletedPayload {
  type: 'stage.completed';
  stageName: string;
  executionTimeMs: number;
  assetOutputSummary: string;
}

// ---------------------------------------------------------------------------
// Discriminated union
// ---------------------------------------------------------------------------

export type StageEventPayload =
  | StageStartedPayload
  | StageProgressUpdatePayload
  | StageRecoverableErrorPayload
  | StageCriticalFailurePayload
  | StageCompletedPayload;

// ---------------------------------------------------------------------------
// Envelope — the shape received over the wire / from the store
// ---------------------------------------------------------------------------

export interface StageEventEnvelope {
  executionId: string;
  timestamp: string; // ISO-8601
  payload: StageEventPayload;
}
