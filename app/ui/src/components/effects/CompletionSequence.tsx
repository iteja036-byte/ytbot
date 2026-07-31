import { motion, AnimatePresence } from 'framer-motion';
import { CheckCircle2, Copy, Sparkles, RotateCcw, FileVideo2, XCircle } from 'lucide-react';
import { usePipelineStore } from '../../core/store';
import { useState } from 'react';
import { formatMs } from '../../lib/utils';

export default function CompletionSequence() {
  const phase = usePipelineStore((s) => s.phase);
  const outputUrl = usePipelineStore((s) => s.outputUrl);
  const outputPath = usePipelineStore((s) => s.outputPath);
  const errorMessage = usePipelineStore((s) => s.errorMessage);
  const startTime = usePipelineStore((s) => s.startTime);
  const reset = usePipelineStore((s) => s.reset);
  const [copied, setCopied] = useState(false);

  const isVisible = phase === 'completed' || phase === 'failed';

  const isSuccess = phase === 'completed';
  const durationMs = startTime ? Date.now() - startTime : 0;

  const handleCopy = () => {
    if (outputUrl) {
      navigator.clipboard.writeText(outputUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  return (
    <AnimatePresence>
      {isVisible && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.8 }}
          className="fixed inset-0 z-50 flex items-center justify-center"
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ duration: 1.5 }}
            className={`absolute inset-0 ${isSuccess ? 'bg-gradient-to-b from-amber-900/30 via-primary-900/10 to-surface-dark' : 'bg-gradient-to-b from-red-900/30 via-primary-900/10 to-surface-dark'}`}
          />

          <div className="relative z-10 flex flex-col items-center text-center px-8">
            <motion.div
              initial={{ scale: 0, rotate: -180 }}
              animate={{ scale: 1, rotate: 0 }}
              transition={{
                type: 'spring',
                stiffness: 200,
                damping: 15,
                delay: 0.5,
              }}
              className="mb-6"
            >
              <div
                className={`w-20 h-20 rounded-full ${isSuccess ? 'bg-success/20 border-success/40' : 'bg-error/20 border-error/40'} border-2 flex items-center justify-center ${isSuccess ? 'shadow-glow-success' : 'shadow-glow-error'}`}
              >
                {isSuccess ? (
                  <CheckCircle2 className="w-10 h-10 text-success" />
                ) : (
                  <XCircle className="w-10 h-10 text-error" />
                )}
              </div>
            </motion.div>

            <motion.h1
              initial={{ opacity: 0, y: 30 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.8, duration: 0.8 }}
              className={`font-display text-5xl font-bold text-transparent bg-clip-text mb-3 ${isSuccess ? 'bg-gradient-to-r from-primary-300 via-amber-200 to-accent-300' : 'bg-gradient-to-r from-red-300 via-red-200 to-orange-300'}`}
              style={
                isSuccess
                  ? { filter: 'drop-shadow(0 0 30px rgba(0, 212, 255, 0.3))' }
                  : { filter: 'drop-shadow(0 0 30px rgba(255, 0, 0, 0.3))' }
              }
            >
              {isSuccess ? 'Creation Complete' : 'Pipeline Failed'}
            </motion.h1>

            <motion.p
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 1.2, duration: 0.6 }}
              className="text-text-secondary text-base mb-4 max-w-md"
            >
              {isSuccess
                ? 'Your video has been generated successfully.'
                : 'The pipeline encountered an error.'}
            </motion.p>

            {isSuccess && outputUrl && (
              <motion.div
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 1.6, duration: 0.6 }}
                className="glass rounded-xl p-4 flex items-center gap-3 mb-4"
              >
                <FileVideo2 className="w-5 h-5 text-primary-400 flex-shrink-0" />
                <span className="font-mono text-sm text-primary-300 truncate max-w-[300px]">
                  {outputPath || outputUrl}
                </span>
                <button
                  onClick={handleCopy}
                  className="flex-shrink-0 p-2 rounded-lg hover:bg-white/[0.05] transition-colors"
                >
                  {copied ? (
                    <CheckCircle2 className="w-4 h-4 text-success" />
                  ) : (
                    <Copy className="w-4 h-4 text-text-muted" />
                  )}
                </button>
              </motion.div>
            )}

            {isSuccess && outputUrl && (
              <motion.a
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 1.8, duration: 0.6 }}
                href={outputUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="px-6 py-2.5 rounded-xl bg-gradient-to-r from-primary-500/20 to-accent-500/20 border border-primary-500/30 font-display text-xs tracking-wider text-primary-300 hover:shadow-glow-md transition-all duration-300 mb-2 inline-block"
              >
                Download MP4
              </motion.a>
            )}

            {outputPath && (
              <motion.p
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 2, duration: 0.6 }}
                className="text-[10px] text-text-muted/60 font-mono mb-1"
              >
                {formatMs(durationMs)}
              </motion.p>
            )}

            {!isSuccess && errorMessage && (
              <motion.div
                initial={{ opacity: 0, y: 20 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ delay: 1.6, duration: 0.6 }}
                className="glass rounded-xl p-4 mb-6 max-w-md"
              >
                <p className="font-mono text-xs text-error leading-relaxed break-all">
                  {errorMessage}
                </p>
              </motion.div>
            )}

            <motion.div
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 2.2, duration: 0.6 }}
              className="flex gap-4"
            >
              <motion.button
                onClick={reset}
                whileHover={{ scale: 1.02 }}
                whileTap={{ scale: 0.98 }}
                className="px-8 py-3 rounded-xl bg-gradient-to-r from-primary-500/20 to-accent-500/20 border border-primary-500/30 font-display text-xs tracking-wider text-primary-300 hover:shadow-glow-md transition-all duration-300 flex items-center gap-2"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Create Another
              </motion.button>
            </motion.div>
          </div>

          {isSuccess &&
            [...Array(30)].map((_, i) => (
              <motion.div
                key={i}
                className="absolute pointer-events-none"
                initial={{
                  x: '50%',
                  y: '50%',
                  opacity: 1,
                  scale: 0,
                }}
                animate={{
                  x: `${Math.random() * 100}%`,
                  y: `${Math.random() * 100}%`,
                  opacity: 0,
                  scale: Math.random() * 2 + 0.5,
                }}
                transition={{
                  duration: 2 + Math.random() * 3,
                  delay: 1 + Math.random() * 2,
                  ease: 'easeOut',
                }}
              >
                <Sparkles
                  className="w-4 h-4"
                  style={{
                    color:
                      Math.random() > 0.5
                        ? '#00d4ff'
                        : Math.random() > 0.5
                          ? '#fcd34d'
                          : '#7c3aed',
                  }}
                />
              </motion.div>
            ))}
        </motion.div>
      )}
    </AnimatePresence>
  );
}
