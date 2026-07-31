import { motion } from 'framer-motion';
import {
  Brain,
  Search,
  FileText,
  Image,
  Volume2,
  Film,
  Type,
  Camera,
  Tags,
  Upload,
  Bell,
  CheckCircle2,
  XCircle,
  SkipForward,
  Loader2,
} from 'lucide-react';
import type { StageStatus } from '../../core/types';
import { formatMs } from '../../lib/utils';
import { cn } from '../../lib/utils';

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  planner: Brain,
  research: Search,
  script: FileText,
  asset_collection: Image,
  voiceover: Volume2,
  video_generation: Film,
  subtitles: Type,
  thumbnail: Camera,
  metadata: Tags,
  upload: Upload,
  notification: Bell,
};

const STATUS_STYLES: Record<StageStatus, { border: string; glow: string; text: string }> = {
  pending: {
    border: 'border-white/[0.04]',
    glow: '',
    text: 'text-text-muted',
  },
  running: {
    border: 'border-primary-500/40',
    glow: 'shadow-glow-sm',
    text: 'text-primary-300',
  },
  completed: {
    border: 'border-success/30',
    glow: 'shadow-glow-success',
    text: 'text-success',
  },
  failed: {
    border: 'border-error/30',
    glow: 'shadow-glow-error',
    text: 'text-error',
  },
  skipped: {
    border: 'border-white/[0.03]',
    glow: '',
    text: 'text-text-muted/50',
  },
};

function StatusIcon({ status }: { status: StageStatus }) {
  switch (status) {
    case 'completed':
      return <CheckCircle2 className="w-4 h-4 text-success" />;
    case 'failed':
      return <XCircle className="w-4 h-4 text-error" />;
    case 'skipped':
      return <SkipForward className="w-4 h-4 text-text-muted/50" />;
    case 'running':
      return <Loader2 className="w-4 h-4 text-primary-300 animate-spin" />;
    default:
      return <div className="w-1.5 h-1.5 rounded-full bg-white/10" />;
  }
}

export default function StageNode({
  stageId,
  index,
  label,
  status,
  duration,
  isLast,
}: {
  stageId: string;
  index: number;
  label: string;
  status: StageStatus;
  duration: number | null;
  isLast: boolean;
}) {
  const Icon = ICONS[stageId] || Brain;
  const styles = STATUS_STYLES[status];

  return (
    <motion.div
      layout
      className={cn(
        'relative flex items-center gap-3 px-4 py-3 rounded-xl border transition-all duration-500',
        styles.border,
        styles.glow,
        status === 'running' ? 'glass' : 'glass-card',
        status === 'pending' ? 'opacity-40' : 'opacity-100',
      )}
      initial={false}
      animate={{
        scale: status === 'running' ? 1.02 : 1,
        opacity: status === 'pending' ? 0.4 : 1,
      }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
    >
      <div
        className={cn(
          'flex-shrink-0 w-8 h-8 rounded-lg flex items-center justify-center text-xs font-mono font-semibold transition-all duration-500',
          status === 'running'
            ? 'bg-primary-500/20 text-primary-300'
            : status === 'completed'
              ? 'bg-success/20 text-success'
              : status === 'failed'
                ? 'bg-error/20 text-error'
                : 'bg-white/5 text-text-muted',
        )}
      >
        {String(index + 1).padStart(2, '0')}
      </div>

      <Icon
        className={cn(
          'w-4 h-4 flex-shrink-0 transition-colors duration-500',
          styles.text,
        )}
      />

      <span
        className={cn(
          'flex-1 font-body text-sm font-medium transition-colors duration-500',
          styles.text,
        )}
      >
        {label}
      </span>

      <div className="flex-shrink-0 flex items-center gap-2">
        {duration !== null && (
          <span className="font-mono text-[10px] text-text-muted/60 tabular-nums">
            {formatMs(duration)}
          </span>
        )}
        <StatusIcon status={status} />
      </div>

      {status === 'running' && (
        <motion.div
          className="absolute inset-0 rounded-xl border border-primary-500/20"
          animate={{
            opacity: [0.4, 1, 0.4],
          }}
          transition={{
            duration: 2,
            repeat: Infinity,
            ease: 'easeInOut',
          }}
        />
      )}
    </motion.div>
  );
}
