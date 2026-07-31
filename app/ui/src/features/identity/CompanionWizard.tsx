import { useState, useCallback } from 'react';
import { useIdentity } from '../../api/IdentityContext';
import { IdentityClient, type CompanionIdentity } from '../../api/identityClient';

// ---------------------------------------------------------------------------
// Preset options
// ---------------------------------------------------------------------------

export interface PresetOption {
  id: string;
  label: string;
  description: string;
}

export const APPEARANCE_PRESETS: PresetOption[] = [
  { id: 'preset_classic', label: 'Classic', description: 'Traditional companion look' },
  { id: 'preset_sleek', label: 'Sleek', description: 'Modern minimalist design' },
  { id: 'preset_rugged', label: 'Rugged', description: 'Industrial sturdy aesthetic' },
  { id: 'preset_ethereal', label: 'Ethereal', description: 'Light and mystical presence' },
  { id: 'preset_neon', label: 'Neon', description: 'Bold cyberpunk style' },
];

export const VOICE_PRESETS: PresetOption[] = [
  { id: 'voice_neural', label: 'Neural', description: 'Natural conversational tone' },
  { id: 'voice_warm', label: 'Warm', description: 'Friendly and inviting' },
  { id: 'voice_crisp', label: 'Crisp', description: 'Clear and precise' },
  { id: 'voice_deep', label: 'Deep', description: 'Rich resonant voice' },
  { id: 'voice_bright', label: 'Bright', description: 'Energetic and upbeat' },
];

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface CompanionWizardProps {
  client: IdentityClient;
  onComplete?: () => void;
  onCancel?: () => void;
}

export interface StepNameProps {
  value: string;
  onChange: (value: string) => void;
  onNext: () => void;
  onCancel: () => void;
}

export interface StepAppearanceProps {
  presets: PresetOption[];
  selected: string;
  onSelect: (id: string) => void;
  onBack: () => void;
  onNext: () => void;
}

export interface StepVoiceProps {
  presets: PresetOption[];
  selected: string;
  displayName: string;
  appearanceLabel: string;
  onSelect: (id: string) => void;
  onBack: () => void;
  onSubmit: () => void;
  submitting: boolean;
}

// ---------------------------------------------------------------------------
// Step 1 — Name
// ---------------------------------------------------------------------------

export function StepName({ value, onChange, onNext, onCancel }: StepNameProps) {
  const canNext = value.trim().length > 0;

  return (
    <div>
      <div className="text-[10px] text-text-muted/70 uppercase tracking-wider font-display mb-1">
        Step 1 of 3
      </div>
      <div className="text-sm text-text-primary font-display mb-3">Name your companion</div>

      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && canNext) onNext(); }}
        placeholder="Enter display name..."
        className="w-full bg-white/[0.03] border border-white/[0.06] rounded-xl px-4 py-2.5 text-sm text-text-primary placeholder-text-muted/40 outline-none font-body focus:border-primary-500/40 transition-colors"
        autoFocus
      />

      <div className="flex items-center justify-between mt-6">
        <button
          type="button"
          onClick={onCancel}
          className="text-[10px] text-text-muted/60 hover:text-text-muted transition-colors tracking-wider uppercase font-display"
        >
          Cancel
        </button>
        <button
          type="button"
          onClick={onNext}
          disabled={!canNext}
          className={`px-5 py-2 rounded-xl font-display text-xs tracking-wider uppercase transition-all duration-300 ${
            canNext
              ? 'bg-gradient-to-r from-primary-500/20 to-accent-500/20 text-primary-300 border border-primary-500/30 hover:shadow-glow-md hover:border-primary-500/50'
              : 'bg-white/[0.03] text-text-muted/40 cursor-not-allowed'
          }`}
        >
          Next
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Step 2 — Appearance preset
// ---------------------------------------------------------------------------

export function StepAppearance({ presets, selected, onSelect, onBack, onNext }: StepAppearanceProps) {
  return (
    <div>
      <div className="text-[10px] text-text-muted/70 uppercase tracking-wider font-display mb-1">
        Step 2 of 3
      </div>
      <div className="text-sm text-text-primary font-display mb-3">Choose appearance</div>

      <div className="space-y-1.5">
        {presets.map((p) => (
          <button
            key={p.id}
            type="button"
            onClick={() => onSelect(p.id)}
            className={`w-full text-left p-3 rounded-2xl border transition-colors ${
              selected === p.id
                ? 'bg-white/[0.04] border-primary-500/50'
                : 'bg-white/[0.02] border-white/[0.04] hover:border-primary-500/30'
            }`}
          >
            <div className="font-display text-sm text-text-primary">{p.label}</div>
            <div className="text-[10px] text-text-muted/60 font-mono mt-0.5">{p.description}</div>
          </button>
        ))}
      </div>

      <div className="flex items-center justify-between mt-4">
        <button
          type="button"
          onClick={onBack}
          className="text-[10px] text-text-muted/60 hover:text-text-muted transition-colors tracking-wider uppercase font-display"
        >
          Back
        </button>
        <button
          type="button"
          onClick={onNext}
          disabled={!selected}
          className={`px-5 py-2 rounded-xl font-display text-xs tracking-wider uppercase transition-all duration-300 ${
            selected
              ? 'bg-gradient-to-r from-primary-500/20 to-accent-500/20 text-primary-300 border border-primary-500/30 hover:shadow-glow-md hover:border-primary-500/50'
              : 'bg-white/[0.03] text-text-muted/40 cursor-not-allowed'
          }`}
        >
          Next
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Step 3 — Voice preset + review
// ---------------------------------------------------------------------------

export function StepVoice({
  presets,
  selected,
  displayName,
  appearanceLabel,
  onSelect,
  onBack,
  onSubmit,
  submitting,
}: StepVoiceProps) {
  return (
    <div>
      <div className="text-[10px] text-text-muted/70 uppercase tracking-wider font-display mb-1">
        Step 3 of 3
      </div>
      <div className="text-sm text-text-primary font-display mb-3">Choose voice &amp; review</div>

      <div className="text-[10px] text-text-muted/70 uppercase tracking-wider font-display mb-1.5">
        Voice
      </div>
      <div className="space-y-1.5 mb-4">
        {presets.map((p) => (
          <button
            key={p.id}
            type="button"
            onClick={() => onSelect(p.id)}
            className={`w-full text-left p-3 rounded-2xl border transition-colors ${
              selected === p.id
                ? 'bg-white/[0.04] border-primary-500/50'
                : 'bg-white/[0.02] border-white/[0.04] hover:border-primary-500/30'
            }`}
          >
            <div className="font-display text-sm text-text-primary">{p.label}</div>
            <div className="text-[10px] text-text-muted/60 font-mono mt-0.5">{p.description}</div>
          </button>
        ))}
      </div>

      <div className="bg-white/[0.02] border border-white/[0.04] rounded-2xl p-3 space-y-1.5">
        <div className="text-[10px] text-text-muted/70 uppercase tracking-wider font-display">
          Summary
        </div>
        <div className="flex items-center justify-between">
          <span className="text-[10px] text-text-muted/60">Name</span>
          <span className="text-[11px] text-text-primary font-body">{displayName}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-[10px] text-text-muted/60">Appearance</span>
          <span className="text-[11px] text-text-primary font-body">{appearanceLabel}</span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-[10px] text-text-muted/60">Voice</span>
          <span className="text-[11px] text-text-primary font-body">
            {presets.find((p) => p.id === selected)?.label ?? ''}
          </span>
        </div>
      </div>

      <div className="flex items-center justify-between mt-4">
        <button
          type="button"
          onClick={onBack}
          disabled={submitting}
          className="text-[10px] text-text-muted/60 hover:text-text-muted transition-colors tracking-wider uppercase font-display disabled:opacity-40"
        >
          Back
        </button>
        <button
          type="button"
          onClick={onSubmit}
          disabled={!selected || submitting}
          className={`px-5 py-2 rounded-xl font-display text-xs tracking-wider uppercase transition-all duration-300 ${
            !selected || submitting
              ? 'bg-white/[0.03] text-text-muted/40 cursor-not-allowed'
              : 'bg-gradient-to-r from-primary-500/20 to-accent-500/20 text-primary-300 border border-primary-500/30 hover:shadow-glow-md hover:border-primary-500/50'
          }`}
        >
          {submitting ? 'Creating...' : 'Create'}
        </button>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Wizard
// ---------------------------------------------------------------------------

function generateId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `companion_${crypto.randomUUID()}`;
  }
  return `companion_${Date.now()}_${Math.random().toString(36).substring(2, 8)}`;
}

export default function CompanionWizard({ client, onComplete, onCancel }: CompanionWizardProps) {
  const { setIdentity } = useIdentity();

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [displayName, setDisplayName] = useState('');
  const [appearancePresetId, setAppearancePresetId] = useState('');
  const [voiceConfigId, setVoiceConfigId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = useCallback(async () => {
    setSubmitting(true);
    setError(null);

    try {
      const payload = {
        identity_id: generateId(),
        display_name: displayName.trim(),
        appearance_preset_id: appearancePresetId,
        voice_config_id: voiceConfigId,
      };
      const result = await client.createIdentity(payload);
      setIdentity(result);
      onComplete?.();
    } catch (err: unknown) {
      const message = err instanceof Error ? err.message : 'Failed to create companion';
      setError(message);
    } finally {
      setSubmitting(false);
    }
  }, [client, displayName, appearancePresetId, voiceConfigId, setIdentity, onComplete]);

  const appearanceLabel =
    APPEARANCE_PRESETS.find((p) => p.id === appearancePresetId)?.label ?? appearancePresetId;

  return (
    <div className="bg-white/[0.02] border border-white/[0.04] rounded-2xl p-4">
      {error && (
        <div className="mb-3 text-sm text-error font-body">{error}</div>
      )}

      {step === 1 && (
        <StepName
          value={displayName}
          onChange={setDisplayName}
          onNext={() => setStep(2)}
          onCancel={onCancel ?? (() => {})}
        />
      )}

      {step === 2 && (
        <StepAppearance
          presets={APPEARANCE_PRESETS}
          selected={appearancePresetId}
          onSelect={setAppearancePresetId}
          onBack={() => setStep(1)}
          onNext={() => setStep(3)}
        />
      )}

      {step === 3 && (
        <StepVoice
          presets={VOICE_PRESETS}
          selected={voiceConfigId}
          displayName={displayName}
          appearanceLabel={appearanceLabel}
          onSelect={setVoiceConfigId}
          onBack={() => setStep(2)}
          onSubmit={handleSubmit}
          submitting={submitting}
        />
      )}
    </div>
  );
}
