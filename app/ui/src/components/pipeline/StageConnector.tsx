import { motion } from 'framer-motion';
import { cn } from '../../lib/utils';
import type { StageStatus } from '../../core/types';

export default function StageConnector({
  status,
}: {
  status: [StageStatus, StageStatus];
}) {
  const [fromStatus, toStatus] = status;
  const isActive = fromStatus === 'completed' && toStatus === 'running';
  const isDone = fromStatus === 'completed' && toStatus === 'completed';
  const isWaiting = fromStatus !== 'completed';

  return (
    <div className="flex justify-center py-1">
      <div className="relative w-px h-6">
        <div
          className={cn(
            'absolute inset-0 transition-colors duration-500',
            isDone
              ? 'bg-gradient-to-b from-success/40 to-success/20'
              : isActive
                ? 'bg-gradient-to-b from-primary-500 to-primary-500/20'
                : 'bg-white/[0.03]',
          )}
        />

        {isActive && (
          <motion.div
            className="absolute top-0 left-1/2 -translate-x-1/2 w-1 h-3 rounded-full bg-primary-500 shadow-glow-sm"
            animate={{
              top: ['0%', '100%'],
              opacity: [1, 0],
            }}
            transition={{
              duration: 1.2,
              repeat: Infinity,
              ease: 'easeInOut',
            }}
          />
        )}

        {isDone && (
          <div className="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2 w-1 h-1 rounded-full bg-success shadow-glow-sm" />
        )}
      </div>
    </div>
  );
}
