export interface ColorScheme {
  bodyColor: string;
  accentColor: string;
  displayLabel: string;
}

export const APPEARANCE_PRESET_COLORS: Record<string, ColorScheme> = {
  preset_classic:  { bodyColor: '#1a1a2e', accentColor: '#00d4ff', displayLabel: 'Classic' },
  preset_sleek:    { bodyColor: '#1e1e2e', accentColor: '#a78bfa', displayLabel: 'Sleek' },
  preset_rugged:   { bodyColor: '#2a1f1a', accentColor: '#f59e0b', displayLabel: 'Rugged' },
  preset_ethereal: { bodyColor: '#1a1a2e', accentColor: '#34d399', displayLabel: 'Ethereal' },
  preset_neon:     { bodyColor: '#1a0a1e', accentColor: '#f472b6', displayLabel: 'Neon' },
};

export function getColorScheme(presetId: string): ColorScheme {
  return APPEARANCE_PRESET_COLORS[presetId] ?? APPEARANCE_PRESET_COLORS.preset_classic;
}
