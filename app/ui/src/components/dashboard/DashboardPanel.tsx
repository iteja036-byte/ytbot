import { motion, AnimatePresence } from 'framer-motion';
import { usePipelineStore } from '../../core/store';
import { STAGES } from '../../lib/constants';
import { formatMs } from '../../lib/utils';

function KeyValue({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex items-center justify-between py-1">
      <span className="text-[10px] text-text-muted/70 uppercase tracking-wider">{label}</span>
      <span className={`text-[11px] text-text-primary/80 ${mono ? 'font-mono' : 'font-body'}`}>
        {value}
      </span>
    </div>
  );
}

export default function DashboardPanel() {
  const currentStage = usePipelineStore((s) => s.currentStage);
  const phase = usePipelineStore((s) => s.phase);
  const stages = usePipelineStore((s) => s.stages);
  const completedStages = usePipelineStore((s) => s.completedStages);
  const progress = usePipelineStore((s) => s.progress);
  const startTime = usePipelineStore((s) => s.startTime);

  const elapsedMs = startTime ? Date.now() - startTime : 0;

  const currentStageData = currentStage ? stages[currentStage] : null;
  const stageOutput = currentStageData?.output;

  const completedStagesData = completedStages.map((id) => ({
    id,
    label: STAGES.find((s) => s.id === id)?.label || id,
    duration: stages[id]?.duration,
  }));

  if (phase === 'idle') return null;

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        className="glass rounded-2xl p-4 space-y-3"
      >
        {/* Progress bar */}
        <div>
          <div className="flex items-center justify-between mb-1.5">
            <span className="text-[10px] text-text-muted uppercase tracking-wider">Progress</span>
            <span className="font-mono text-[10px] text-primary-300 tabular-nums">
              {Math.round(progress)}%
            </span>
          </div>
          <div className="h-1 rounded-full bg-white/[0.03] overflow-hidden">
            <motion.div
              className="h-full rounded-full bg-gradient-to-r from-primary-500 to-accent-500"
              initial={{ width: 0 }}
              animate={{ width: `${progress}%` }}
              transition={{ duration: 0.5, ease: 'easeOut' }}
            />
          </div>
        </div>

        {/* Current stage output */}
        {currentStage && stageOutput && (
          <div>
            <h3 className="text-[10px] text-text-muted uppercase tracking-wider mb-2">
              Stage Data
            </h3>
            <div className="space-y-0.5">
              {Object.entries(stageOutput).slice(0, 5).map(([key, val]) => (
                <KeyValue
                  key={key}
                  label={key.replace(/_/g, ' ')}
                  value={String(val).slice(0, 40)}
                  mono={typeof val === 'number'}
                />
              ))}
            </div>
          </div>
        )}

        {/* Completed stages timing */}
        {completedStagesData.length > 0 && (
          <div>
            <h3 className="text-[10px] text-text-muted uppercase tracking-wider mb-2">
              Stage Timing
            </h3>
            <div className="space-y-0.5">
              {completedStagesData.slice(-5).map((s) => (
                <KeyValue
                  key={s.id}
                  label={s.label}
                  value={s.duration ? formatMs(s.duration) : '—'}
                  mono
                />
              ))}
            </div>
          </div>
        )}

        {/* Elapsed time */}
        <div className="pt-2 border-t border-white/[0.04]">
          <KeyValue
            label="Elapsed"
            value={formatMs(elapsedMs)}
            mono
          />
        </div>
      </motion.div>
    </AnimatePresence>
  );
}
