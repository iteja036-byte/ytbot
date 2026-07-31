// ---------------------------------------------------------------------------
// useCreatorWorkflow — derive the current UI workflow step from pipeline state
//
// Maps the Zustand pipeline store into four cinematic viewport phases that
// the SpatialCameraChoreographer consumes.
// ---------------------------------------------------------------------------

import { usePipelineStore } from './store';

export type WorkflowStep =
  | 'DASHBOARD'
  | 'WIZARD_INTAKE'
  | 'LIVE_GENERATION_VIEW'
  | 'PREVIEW_EXPORT_VIEW';

/**
 * Derive the current high-level workflow step from the pipeline store.
 *
 *   DASHBOARD              — idle, no prompt entered
 *   WIZARD_INTAKE          — idle, prompt typed but pipeline not started
 *   LIVE_GENERATION_VIEW   — pipeline running
 *   PREVIEW_EXPORT_VIEW    — pipeline completed or failed
 */
export function useCreatorWorkflow(): WorkflowStep {
  const phase = usePipelineStore((s) => s.phase);
  const prompt = usePipelineStore((s) => s.prompt);

  if (phase === 'idle' && prompt.length === 0) return 'DASHBOARD';
  if (phase === 'idle' && prompt.length > 0) return 'WIZARD_INTAKE';
  if (phase === 'running') return 'LIVE_GENERATION_VIEW';
  return 'PREVIEW_EXPORT_VIEW';
}
