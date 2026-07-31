import { motion } from 'framer-motion';
import { Sparkles } from 'lucide-react';
import { usePipelineStore } from '../../core/store';
import { cn } from '../../lib/utils';

export default function StartButton({ disabled }: { disabled: boolean }) {
  const startPipeline = usePipelineStore((s) => s.startPipeline);
  const phase = usePipelineStore((s) => s.phase);

  const isRunning = phase === 'running';

  return (
    <motion.button
      onClick={startPipeline}
      disabled={disabled}
      whileHover={!disabled ? { scale: 1.02 } : undefined}
      whileTap={!disabled ? { scale: 0.98 } : undefined}
      className={cn(
        'flex-shrink-0 px-6 py-2.5 rounded-xl font-display text-xs tracking-wider uppercase transition-all duration-300',
        disabled
          ? 'bg-white/[0.03] text-text-muted/40 cursor-not-allowed'
          : isRunning
            ? 'bg-primary-500/10 text-primary-300 border border-primary-500/20 cursor-wait'
            : 'bg-gradient-to-r from-primary-500/20 to-accent-500/20 text-primary-300 border border-primary-500/30 hover:shadow-glow-md hover:border-primary-500/50 active:shadow-glow-sm',
      )}
    >
      <span className="flex items-center gap-2">
        {isRunning ? (
          <>
            <motion.span
              animate={{ rotate: 360 }}
              transition={{ duration: 2, repeat: Infinity, ease: 'linear' }}
              className="block w-3 h-3 border-2 border-primary-500/60 border-t-transparent rounded-full"
            />
            Running
          </>
        ) : (
          <>
            <Sparkles className="w-3.5 h-3.5" />
            Create
          </>
        )}
      </span>
    </motion.button>
  );
}
