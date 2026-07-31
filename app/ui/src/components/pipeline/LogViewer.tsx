import { usePipelineLogs } from '../../hooks/usePipelineLogs';
import { getStageColor } from '../../lib/constants';

export function LogViewer() {
  const { logEntries, bottomRef, phase, currentStage, totalEntries } = usePipelineLogs();

  if (phase === 'idle') {
    return (
      <div style={{
        fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
        fontSize: '12px',
        color: '#6b7280',
        padding: '16px',
        textAlign: 'center',
        borderTop: '1px solid rgba(255,255,255,0.06)',
      }}>
        Awaiting your command...
      </div>
    );
  }

  if (logEntries.length === 0) {
    return (
      <div style={{
        fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
        fontSize: '12px',
        color: '#6b7280',
        padding: '16px',
        textAlign: 'center',
        borderTop: '1px solid rgba(255,255,255,0.06)',
      }}>
        {phase === 'running' ? 'Starting pipeline...' : 'No output recorded.'}
      </div>
    );
  }

  return (
    <div style={{
      borderTop: '1px solid rgba(255,255,255,0.06)',
      background: 'rgba(0,0,0,0.3)',
      padding: '8px 0',
      maxHeight: '200px',
      overflow: 'hidden',
      display: 'flex',
      flexDirection: 'column',
    }}>
      <div style={{
        display: 'flex',
        justifyContent: 'space-between',
        padding: '0 16px 6px',
        fontSize: '10px',
        textTransform: 'uppercase',
        letterSpacing: '0.1em',
        color: '#6b7280',
      }}>
        <span>Pipeline Log</span>
        <span>{totalEntries} lines{currentStage ? ` · active: ${currentStage}` : ''}</span>
      </div>
      <div style={{
        overflowY: 'auto',
        flex: 1,
        padding: '0 16px',
      }}>
        {logEntries.map((entry, i) => {
          const stage = entry.stage;
          const color = stage ? getStageColor(stage) : '#6b7280';
          const time = typeof entry.timestamp === 'number'
            ? new Date(entry.timestamp * 1000)
            : new Date(entry.timestamp);
          const timeStr = `${time.getMinutes().toString().padStart(2, '0')}:${time.getSeconds().toString().padStart(2, '0')}`;

          return (
            <div
              key={i}
              style={{
                fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
                fontSize: '11px',
                lineHeight: '1.6',
                color: entry.level === 'error' ? '#ef4444' : entry.level === 'warn' ? '#f59e0b' : '#d1d5db',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-all',
              }}
            >
              <span style={{ color: '#4b5563', marginRight: '8px' }}>{timeStr}</span>
              {stage && <span style={{ color, marginRight: '8px' }}>[{stage}]</span>}
              {entry.message || '\u00A0'}
            </div>
          );
        })}
        <div ref={bottomRef} />
      </div>
    </div>
  );
}
