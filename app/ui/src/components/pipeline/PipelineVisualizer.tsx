import { usePipelineStore } from '../../core/store';
import { getStageLabel } from '../../lib/constants';
import StageNode from './StageNode';
import StageConnector from './StageConnector';

export default function PipelineVisualizer() {
  const stages = usePipelineStore((s) => s.stages);
  const phase = usePipelineStore((s) => s.phase);
  const completedStages = usePipelineStore((s) => s.completedStages);
  const stageIds = Object.keys(stages);
  const totalStages = stageIds.length;

  return (
    <div className="flex-1 flex flex-col min-h-0">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-display text-[10px] tracking-[0.2em] text-text-muted uppercase">
          Pipeline
        </h2>
        {phase !== 'idle' && (
          <span className="font-mono text-[10px] text-text-muted/60 tabular-nums">
            {completedStages.length}/{totalStages || '?'}
          </span>
        )}
      </div>

      <div className="flex-1 overflow-y-auto pr-1 custom-scrollbar">
        <div className="flex flex-col">
          {stageIds.map((stageId, i) => (
            <div key={stageId}>
              <StageNode
                stageId={stageId}
                index={i}
                label={getStageLabel(stageId)}
                status={stages[stageId]?.status || 'pending'}
                duration={stages[stageId]?.duration ?? null}
                isLast={i === stageIds.length - 1}
              />

              {i < stageIds.length - 1 && (
                <StageConnector
                  status={[
                    stages[stageId]?.status || 'pending',
                    stages[stageIds[i + 1]]?.status || 'pending',
                  ]}
                />
              )}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
