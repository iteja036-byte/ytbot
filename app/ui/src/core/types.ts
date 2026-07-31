export type StageStatus = 'pending' | 'running' | 'completed' | 'failed' | 'skipped';

export type GuardianMood =
  | 'idle'
  | 'listening'
  | 'speaking'
  | 'react_positive'
  | 'react_negative'
  | 'triumph';

export type PipelinePhase = 'idle' | 'running' | 'completed' | 'failed';

export interface PipelineEvent {
  schema_version: string;
  job_id: string;
  stage: string | null;
  progress: number;
  severity: string;
  timestamp: string;
  message: string;
  payload: Record<string, unknown>;
  event_type: string;
}

export interface SceneContractData {
  sceneId: string;
  jobId: string;
  prompt: string;
  visualPrompt: string;
  voiceover: string;
  soundDesign: string;
  status: 'PENDING' | 'GENERATING' | 'COMPLETE' | 'FAILED';
  startedAt: string | null;
  completedAt: string | null;
  outputPath: string | null;
}

export interface StageData {
  status: StageStatus;
  duration: number | null;
  output: Record<string, unknown> | null;
  error: string | null;
}

export interface LogEntry {
  timestamp: string;
  message: string;
  level: 'info' | 'warn' | 'error' | 'debug';
  stage: string | null;
}

export function severityToLevel(severity: string): LogEntry['level'] {
  switch (severity) {
    case 'ERROR':
    case 'FATAL':
      return 'error';
    case 'WARN':
      return 'warn';
    case 'DEBUG':
      return 'debug';
    default:
      return 'info';
  }
}

export interface PipelineStore {
  phase: PipelinePhase;
  currentStage: string | null;
  completedStages: string[];
  progress: number;
  startTime: number | null;
  stages: Record<string, StageData>;

  scenes: Record<string, SceneContractData>;
  currentSceneId: string | null;

  prompt: string;
  guardianMood: GuardianMood;
  guardianMessage: string;

  executionId: string | null;
  outputPath: string | null;
  outputUrl: string | null;
  errorMessage: string | null;
  logEntries: LogEntry[];

  setPrompt: (prompt: string) => void;
  startPipeline: () => void;
  reset: () => void;
}
