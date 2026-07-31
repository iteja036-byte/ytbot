import { useRef, useEffect, useCallback } from 'react';
import { usePipelineStore } from '../core/store';
import type { LogEntry } from '../core/types';

const MAX_LOG_ENTRIES = 500;

export function usePipelineLogs() {
  const logEntries = usePipelineStore((s) => s.logEntries);
  const phase = usePipelineStore((s) => s.phase);
  const currentStage = usePipelineStore((s) => s.currentStage);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const scrollToBottom = useCallback(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, []);

  useEffect(() => {
    scrollToBottom();
  }, [logEntries, scrollToBottom]);

  const truncated = logEntries.length > MAX_LOG_ENTRIES
    ? logEntries.slice(logEntries.length - MAX_LOG_ENTRIES)
    : logEntries;

  const terminalLines: string[] = truncated.map((entry: LogEntry) => {
    const prefix = entry.stage ? `[${entry.stage}]` : '';
    return `${prefix} ${entry.message}`;
  });

  return {
    logEntries: truncated,
    terminalLines,
    bottomRef,
    scrollToBottom,
    phase,
    currentStage,
    totalEntries: logEntries.length,
  };
}
