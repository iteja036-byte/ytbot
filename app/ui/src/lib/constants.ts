export const STAGES = [
  { id: 'planner', label: 'Planner', icon: 'brain', color: '#00d4ff' },
  { id: 'research', label: 'Research', icon: 'search', color: '#7c3aed' },
  { id: 'script', label: 'Script', icon: 'file-text', color: '#a78bfa' },
  { id: 'asset_collection', label: 'Assets', icon: 'image', color: '#f59e0b' },
  { id: 'voiceover', label: 'Voiceover', icon: 'volume-2', color: '#10b981' },
  { id: 'video_generation', label: 'Video', icon: 'film', color: '#00d4ff' },
  { id: 'subtitles', label: 'Subtitles', icon: 'subtitles', color: '#7c3aed' },
  { id: 'thumbnail', label: 'Thumbnail', icon: 'camera', color: '#f59e0b' },
  { id: 'metadata', label: 'Metadata', icon: 'tags', color: '#3b82f6' },
  { id: 'upload', label: 'Upload', icon: 'upload', color: '#10b981' },
  { id: 'notification', label: 'Notify', icon: 'bell', color: '#a78bfa' },
] as const;

export const STAGE_INDEX = Object.fromEntries(
  STAGES.map((s, i) => [s.id, i])
) as Record<string, number>;

export const PHASE_COLORS = {
  idle: { bg: '#0a0a1a', fog: '#0a0a1a', accent: '#00d4ff' },
  planner: { bg: '#0a0a2e', fog: '#0f0a2e', accent: '#00d4ff' },
  research: { bg: '#0f0a2e', fog: '#1a0a2e', accent: '#7c3aed' },
  script: { bg: '#1a0a2e', fog: '#1a0a3e', accent: '#a78bfa' },
  asset_collection: { bg: '#0a1a2e', fog: '#0a1a1e', accent: '#f59e0b' },
  voiceover: { bg: '#0a2a1e', fog: '#0a2a1e', accent: '#10b981' },
  video_generation: { bg: '#0a2a2e', fog: '#0a1a2e', accent: '#00d4ff' },
  subtitles: { bg: '#1a0a2e', fog: '#1a0a2e', accent: '#7c3aed' },
  thumbnail: { bg: '#2a1a0a', fog: '#2a1a0a', accent: '#f59e0b' },
  metadata: { bg: '#1a1a2e', fog: '#1a1a2e', accent: '#3b82f6' },
  upload: { bg: '#2a2a0a', fog: '#1a2a0a', accent: '#10b981' },
  notification: { bg: '#1a0a2e', fog: '#1a0a2e', accent: '#a78bfa' },
  completed: { bg: '#1a1a0a', fog: '#2a2a0a', accent: '#fcd34d' },
};

export const GUARDIAN_MESSAGES: Record<string, string> = {
  idle: 'Good evening. What are we creating today?',
  listening: 'I sense a new creation taking shape...',
  planner: 'Planning your story... the room prepares to awaken.',
  research: 'Research started. The room hums as data blooms into form.',
  script: 'Script assembly begins. Blueprints are appearing above the table.',
  asset_collection: 'Gathering assets now. Visual fragments are coalescing.',
  voiceover: 'Voicework is taking shape. The companion begins to speak.',
  video_generation: 'Rendering is underway. Lights dim and the room heats.',
  subtitles: 'Text traces appear in the air, synced to the story.',
  thumbnail: 'A spotlight captures the perfect frame.',
  metadata: 'Metadata is being written into the stream.',
  upload: 'Upload started. A portal opens and the output rises.',
  notification: 'It is done.',
  completed: 'Your creation is complete. The forge has delivered it.',
  failed: 'The forge falters... but we will rise again.',
};

export const STAGE_DESCRIPTIONS: Record<string, string> = {
  planner: 'Converting your prompt into a structured production plan. Topic, audience, hook, and creative direction.',
  research: 'Gathering relevant information, key points, sources, and search queries to inform the script.',
  script: 'Writing the full video script with scenes, narration, and timing from the plan and research.',
  asset_collection: 'Searching and downloading images, video clips, and audio assets based on keywords.',
  voiceover: 'Generating text-to-speech voiceover audio from the script content.',
  video_generation: 'Assembling the final video by compositing assets, audio, and effects with FFmpeg.',
  subtitles: 'Creating subtitle tracks with accurate timing and formatting.',
  thumbnail: 'Extracting or generating an eye-catching thumbnail frame from the video.',
  metadata: 'Generating SEO-optimized title, description, tags, and category for the video.',
  upload: 'Uploading the final video to YouTube with all metadata and thumbnail.',
  notification: 'Sending completion notifications and updating job status.',
};

export const API_BASE_URL = 'http://localhost:8766';
export const PIPELINE_API_URL = 'http://localhost:8769';

// ── Dynamic stage display helpers ───────────────────────────────────────
// STAGES above serves as a curated lookup for known stage IDs. Components
// fall back to these helpers when encountering unknown stage names at runtime.

const STAGE_COLOR_PALETTE = [
  '#a78bfa', '#60a5fa', '#34d399', '#f472b6', '#fbbf24',
  '#fb923c', '#38bdf8', '#f87171', '#a3e635', '#c084fc',
  '#fde68a', '#5eead4', '#fdba74', '#93c5fd', '#e2e8f0',
];

function hashString(s: string): number {
  let hash = 0;
  for (let i = 0; i < s.length; i++) {
    hash = ((hash << 5) - hash + s.charCodeAt(i)) | 0;
  }
  return Math.abs(hash);
}

export function getStageColor(stageId: string): string {
  const known = STAGES.find((s) => s.id === stageId);
  if (known) return known.color;
  return STAGE_COLOR_PALETTE[hashString(stageId) % STAGE_COLOR_PALETTE.length];
}

export function getStageLabel(stageId: string): string {
  const known = STAGES.find((s) => s.id === stageId);
  if (known) return known.label;
  return stageId
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}
