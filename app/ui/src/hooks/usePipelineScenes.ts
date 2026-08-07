import { usePipelineStore } from '../core/store';
import type { PipelinePhase, SceneContractData } from '../core/types';

export type SceneStatus = SceneContractData['status'];

export function sceneStatusColor(status: SceneStatus): string {
  switch (status) {
    case 'PENDING':
      return '#6b7280';
    case 'GENERATING':
      return '#00d4ff';
    case 'COMPLETE':
      return '#10b981';
    case 'FAILED':
      return '#ef4444';
  }
}

export function usePipelineScenes() {
  const scenes = usePipelineStore((s) => s.scenes);
  const currentSceneId = usePipelineStore((s) => s.currentSceneId);
  const phase = usePipelineStore((s) => s.phase);

  const sceneList: SceneContractData[] = Object.values(scenes).sort((a, b) =>
    a.sceneId.localeCompare(b.sceneId),
  );

  return {
    scenes: sceneList,
    currentSceneId,
    phase: phase as PipelinePhase,
  };
}
