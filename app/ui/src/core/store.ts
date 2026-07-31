import { create } from 'zustand';
import { GUARDIAN_MESSAGES } from '../lib/constants';
import type { LogEntry, PipelineStore, SceneContractData, StageData, StageStatus } from './types';
import { severityToLevel } from './types';
import { PipelineClient } from '../api/pipelineClient';
import type { PipelineEvent } from '../api/pipelineClient';

const client = new PipelineClient();

function stageCount(stages: Record<string, StageData>): number {
  return Object.keys(stages).length;
}

function computeProgress(completed: string[], stages: Record<string, StageData>): number {
  const total = stageCount(stages);
  return total > 0 ? (completed.length / total) * 100 : 0;
}

export const usePipelineStore = create<PipelineStore>((set, get) => ({
  phase: 'idle',
  currentStage: null,
  completedStages: [],
  progress: 0,
  startTime: null,
  stages: {},

  scenes: {},
  currentSceneId: null,

  prompt: '',
  guardianMood: 'idle',
  guardianMessage: GUARDIAN_MESSAGES.idle,

  executionId: null,
  outputPath: null,
  outputUrl: null,
  errorMessage: null,
  logEntries: [],

  setPrompt: (prompt: string) => {
    set({ prompt, guardianMood: prompt.length > 0 ? 'listening' : 'idle' });
  },

  startPipeline: () => {
    const state = get();
    if (state.phase === 'running') return;

    const prompt = state.prompt;
    if (!prompt.trim()) return;

    set({
      phase: 'running',
      startTime: Date.now(),
      currentStage: null,
      completedStages: [],
      progress: 0,
      stages: {},
      scenes: {},
      currentSceneId: null,
      guardianMood: 'speaking',
      guardianMessage: GUARDIAN_MESSAGES.planner,
      executionId: null,
      outputPath: null,
      outputUrl: null,
      errorMessage: null,
    });

    client
      .startPipeline(prompt)
      .then(({ execution_id }) => {
        set({ executionId: execution_id });

        let cleanup: (() => void) | null = null;

        cleanup = client.streamEvents(
          execution_id,
          (event: PipelineEvent) => {
            const store = get();
            if (store.phase !== 'running') return;

            // ── SceneContract payload interceptor ────────────────────
            const payload = event.payload || {};
            if (payload.scene_id) {
              set({ currentSceneId: payload.scene_id as string });
            }
            if (payload.scene_id && payload.status) {
              const existing = store.scenes[payload.scene_id as string];
              const scene: SceneContractData = {
                sceneId: payload.scene_id as string,
                jobId: (payload.job_id as string) || event.job_id,
                prompt: (payload.prompt as string) || existing?.prompt || '',
                visualPrompt: (payload.visual_prompt as string) || existing?.visualPrompt || '',
                voiceover: (payload.voiceover as string) || existing?.voiceover || '',
                soundDesign: (payload.sound_design as string) || existing?.soundDesign || '',
                status: payload.status as SceneContractData['status'],
                startedAt: (payload.started_at as string) || existing?.startedAt || null,
                completedAt: (payload.completed_at as string) || existing?.completedAt || null,
                outputPath: (payload.output_path as string) || existing?.outputPath || null,
              };
              set({
                scenes: { ...store.scenes, [scene.sceneId]: scene },
              });
            }

            switch (event.event_type) {
              case 'stage.started': {
                const stageId = event.stage || '';
                const existing = store.stages[stageId];
                set({
                  currentStage: stageId,
                  guardianMood: 'speaking',
                  guardianMessage:
                    GUARDIAN_MESSAGES[stageId] || GUARDIAN_MESSAGES.idle,
                  stages: {
                    ...store.stages,
                    [stageId]: existing || {
                      status: 'running' as StageStatus,
                      duration: null,
                      output: null,
                      error: null,
                    },
                  },
                });
                break;
              }
              case 'stage.completed': {
                const stageId = event.stage || '';
                const completed = [...store.completedStages, stageId];
                const stageCount = Object.keys({
                  ...store.stages,
                  [stageId]: { ...store.stages[stageId] },
                }).length;
                set({
                  completedStages: completed,
                  currentStage: null,
                  progress: computeProgress(completed, {
                    ...store.stages,
                    [stageId]: {
                      ...store.stages[stageId],
                      status: 'completed' as StageStatus,
                    },
                  }),
                  guardianMood: 'react_positive',
                  stages: {
                    ...store.stages,
                    [stageId]: {
                      ...store.stages[stageId],
                      status: 'completed' as StageStatus,
                      duration: (event.payload.duration_ms as number) || null,
                    },
                  },
                });
                break;
              }
              case 'stage.failed': {
                const stageId = event.stage || '';
                set({
                  stages: {
                    ...store.stages,
                    [stageId]: {
                      ...store.stages[stageId],
                      status: 'failed' as StageStatus,
                      error: event.message || 'Stage failed',
                    },
                  },
                });
                break;
              }
              case 'log.line': {
                const entry: LogEntry = {
                  timestamp: event.timestamp,
                  message: event.message || '',
                  level: severityToLevel(event.severity),
                  stage: event.stage || null,
                };
                set({
                  logEntries: [...store.logEntries, entry],
                });
                break;
              }
              case 'stage.skipped': {
                const stageId = event.stage || '';
                set({
                  stages: {
                    ...store.stages,
                    [stageId]: {
                      ...store.stages[stageId],
                      status: 'skipped' as StageStatus,
                    },
                  },
                });
                break;
              }
            }
          },
          (error: Error) => {
            set({
              phase: 'failed',
              errorMessage: error.message,
              guardianMood: 'react_negative',
              guardianMessage: GUARDIAN_MESSAGES.failed,
            });
          },
          () => {
            const execId = get().executionId;
            if (execId) {
              client.getStatus(execId).then((status) => {
                const finalStore = get();
                if (finalStore.phase !== 'running') return;

                if (status.status === 'completed') {
                  const outUrl = status.output_path
                    ? client.getOutputUrl(execId, status.output_path)
                    : null;
                  set({
                    phase: 'completed',
                    outputPath: status.output_path,
                    outputUrl: outUrl,
                    progress: 100,
                    guardianMood: 'triumph',
                    guardianMessage: GUARDIAN_MESSAGES.completed,
                  });
                } else {
                  set({
                    phase: 'failed',
                    errorMessage: status.error || 'Pipeline failed',
                    guardianMood: 'react_negative',
                    guardianMessage: GUARDIAN_MESSAGES.failed,
                  });
                }
              }).catch((err: Error) => {
                set({
                  phase: 'failed',
                  errorMessage: err.message,
                  guardianMood: 'react_negative',
                  guardianMessage: GUARDIAN_MESSAGES.failed,
                });
              });
            }
          },
        );
      })
      .catch((err: Error) => {
        set({
          phase: 'failed',
          errorMessage: err.message,
          guardianMood: 'react_negative',
          guardianMessage: GUARDIAN_MESSAGES.failed,
        });
      });
  },

  reset: () => {
    set({
      phase: 'idle',
      currentStage: null,
      completedStages: [],
      progress: 0,
      startTime: null,
      stages: {},
      scenes: {},
      currentSceneId: null,
      prompt: '',
      guardianMood: 'idle',
      guardianMessage: GUARDIAN_MESSAGES.idle,
      executionId: null,
      outputPath: null,
      outputUrl: null,
      errorMessage: null,
      logEntries: [],
    });
  },
}));
