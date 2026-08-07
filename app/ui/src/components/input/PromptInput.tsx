import { useRef, useEffect } from 'react';
import { usePipelineStore } from '../../core/store';

export default function PromptInput() {
  const prompt = usePipelineStore((s) => s.prompt);
  const setPrompt = usePipelineStore((s) => s.setPrompt);
  const phase = usePipelineStore((s) => s.phase);
  const startPipeline = usePipelineStore((s) => s.startPipeline);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (phase !== 'running' && inputRef.current) {
      inputRef.current.focus();
    }
  }, [phase]);

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (prompt.trim()) {
        startPipeline();
      }
    }
  };

  if (phase === 'running') {
    return null;
  }

  return (
    <textarea
      ref={inputRef}
      value={prompt}
      onChange={(e) => setPrompt(e.target.value)}
      onKeyDown={handleKeyDown}
      aria-label="Type your video idea"
      style={{
        position: 'fixed',
        inset: 0,
        opacity: 0,
        zIndex: 20,
        width: '100%',
        height: '100%',
        resize: 'none',
        outline: 'none',
        border: 'none',
        background: 'transparent',
        color: 'transparent',
        caretColor: 'white',
      }}
    />
  );
}
