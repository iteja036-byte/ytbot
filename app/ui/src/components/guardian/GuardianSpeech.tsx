import { useState, useEffect, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { usePipelineStore } from '../../core/store';
import { STAGE_DESCRIPTIONS } from '../../lib/constants';

function useTypewriter(text: string, speed: number = 25): string {
  const [displayed, setDisplayed] = useState('');
  const indexRef = useRef(0);

  useEffect(() => {
    setDisplayed('');
    indexRef.current = 0;

    if (!text) return;

    const interval = setInterval(() => {
      if (indexRef.current < text.length) {
        setDisplayed(text.slice(0, indexRef.current + 1));
        indexRef.current++;
      } else {
        clearInterval(interval);
      }
    }, speed);

    return () => clearInterval(interval);
  }, [text, speed]);

  return displayed;
}

export default function GuardianSpeech() {
  const guardianMessage = usePipelineStore((s) => s.guardianMessage);
  const currentStage = usePipelineStore((s) => s.currentStage);
  const phase = usePipelineStore((s) => s.phase);
  const completedStages = usePipelineStore((s) => s.completedStages);

  const displayText = useTypewriter(guardianMessage, 18);

  const stageDescription =
    phase === 'running' && currentStage
      ? STAGE_DESCRIPTIONS[currentStage]
      : null;

  const showDescription = stageDescription && displayText.length >= guardianMessage.length;

  return (
    <AnimatePresence mode="wait">
      <motion.div
        key={guardianMessage}
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        exit={{ opacity: 0, y: -10 }}
        transition={{ duration: 0.3 }}
        className="glass rounded-2xl p-5"
      >
        <div className="flex items-start gap-3">
          <div className="flex-shrink-0 mt-0.5">
            <div className="w-6 h-6 rounded-full bg-primary-500/20 border border-primary-500/30 flex items-center justify-center">
              <div className="w-2 h-2 rounded-full bg-primary-500 shadow-glow-sm" />
            </div>
          </div>

          <div className="flex-1 min-w-0">
            <p className="font-body text-sm text-text-primary leading-relaxed min-h-[1.25em]">
              {displayText}
              <motion.span
                animate={{ opacity: [1, 0] }}
                transition={{ duration: 0.5, repeat: Infinity }}
                className="inline-block w-[2px] h-[1em] bg-primary-500 ml-0.5 align-middle"
              />
            </p>

            <AnimatePresence>
              {showDescription && (
                <motion.p
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: 'auto' }}
                  transition={{ duration: 0.5 }}
                  className="mt-2 text-[11px] text-text-muted leading-relaxed"
                >
                  {stageDescription}
                </motion.p>
              )}
            </AnimatePresence>
          </div>
        </div>
      </motion.div>
    </AnimatePresence>
  );
}
