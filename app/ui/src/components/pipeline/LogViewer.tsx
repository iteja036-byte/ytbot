import { usePipelineLogs } from '../../hooks/usePipelineLogs';
import { usePipelineScenes, sceneStatusColor } from '../../hooks/usePipelineScenes';
import { getStageColor } from '../../lib/constants';
import type { SceneContractData } from '../../core/types';

export function LogViewer() {
  const { logEntries, bottomRef, phase, currentStage, totalEntries } = usePipelineLogs();
  const { scenes, currentSceneId } = usePipelineScenes();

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

  const showScenes = scenes.length > 0;

  return (
    <div style={{
      borderTop: '1px solid rgba(255,255,255,0.06)',
      background: 'rgba(0,0,0,0.3)',
      padding: '8px 0',
      maxHeight: showScenes ? '260px' : '200px',
      overflow: 'hidden',
      display: 'flex',
      flexDirection: 'column',
    }}>
      {showScenes && (
        <div style={{
          padding: '0 16px 8px',
          display: 'flex',
          flexDirection: 'column',
          gap: '4px',
        }}>
          <div style={{
            fontSize: '10px',
            textTransform: 'uppercase',
            letterSpacing: '0.1em',
            color: '#6b7280',
          }}>
            Scenes
          </div>
          <div style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: '6px',
            maxHeight: '56px',
            overflowY: 'auto',
          }}>
            {scenes.map((scene: SceneContractData, i: number) => {
              const active = scene.sceneId === currentSceneId;
              const color = sceneStatusColor(scene.status);
              return (
                <div
                  key={scene.sceneId}
                  title={`${scene.sceneId} — ${scene.status}${scene.visualPrompt || scene.prompt ? `\n${scene.visualPrompt || scene.prompt}` : ''}`}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '6px',
                    padding: '2px 8px',
                    borderRadius: '4px',
                    fontSize: '11px',
                    fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
                    border: `1px solid ${color}${active ? '' : '44'}`,
                    color,
                    background: active ? `${color}1a` : 'transparent',
                    boxShadow: active ? `0 0 8px ${color}40` : 'none',
                  }}
                >
                  <span style={{
                    width: '6px',
                    height: '6px',
                    borderRadius: '50%',
                    background: color,
                    flexShrink: 0,
                  }} />
                  <span>Scene {String(i + 1).padStart(2, '0')}</span>
                  <span style={{ opacity: 0.6 }}>{scene.status}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}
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
      {logEntries.length === 0 ? (
        <div style={{
          fontFamily: "'JetBrains Mono', 'Fira Code', monospace",
          fontSize: '12px',
          color: '#6b7280',
          padding: '8px 16px',
          textAlign: 'center',
        }}>
          {phase === 'running' ? 'Starting pipeline...' : 'No output recorded.'}
        </div>
      ) : (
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
      )}
    </div>
  );
}
