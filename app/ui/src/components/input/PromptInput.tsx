import { useRef, useEffect } from 'react';
import { motion } from 'framer-motion';
import { Sparkles } from 'lucide-react';
import { usePipelineStore } from '../../core/store';
import StartButton from './StartButton';

export default function PromptInput() {
  const prompt = usePipelineStore((s) => s.prompt);
  const setPrompt = usePipelineStore((s) => s.setPrompt);
  const phase = usePipelineStore((s) => s.phase);
  const startPipeline = usePipelineStore((s) => s.startPipeline);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (phase === 'idle' && inputRef.current) {
      inputRef.current.focus();
    }
  }, [phase]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey && prompt.trim()) {
      e.preventDefault();
      startPipeline();
    }
  };

  return (
    <motion.div
      layout
      className="glass-strong rounded-2xl p-4 flex items-end gap-3"
    >
      <div className="flex-shrink-0 self-center">
        <Sparkles className="w-5 h-5 text-primary-500/60" />
      </div>

      <div className="flex-1 min-w-0">
        <textarea
          ref={inputRef}
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Enter your video idea..."
          disabled={phase === 'running'}
          rows={1}
          className="w-full bg-transparent text-sm text-text-primary placeholder-text-muted/40 outline-none resize-none font-body leading-relaxed disabled:opacity-50"
          style={{ minHeight: '1.5em' }}
          onInput={(e) => {
            const el = e.currentTarget;
            el.style.height = 'auto';
            el.style.height = `${Math.min(el.scrollHeight, 80)}px`;
          }}
        />

        <div className="flex items-center gap-2 mt-1.5">
          <span className="text-[10px] text-text-muted/40 font-mono">
            {prompt.length} chars · Enter to create · Shift+Enter for new line
          </span>
        </div>
      </div>

      <StartButton disabled={!prompt.trim() || phase === 'running'} />
    </motion.div>
  );
}
