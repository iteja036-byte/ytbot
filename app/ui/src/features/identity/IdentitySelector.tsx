import { useState, useEffect, useCallback } from 'react';
import { useIdentity } from '../../api/IdentityContext';
import { IdentityClient, type CompanionIdentity } from '../../api/identityClient';

export interface IdentitySelectorProps {
  client: IdentityClient;
  onNavigateCreate?: () => void;
}

export function IdentityCard({
  identity,
  isActive,
  onSelect,
}: {
  identity: CompanionIdentity;
  isActive: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onSelect}
      className={`w-full text-left p-3 rounded-2xl border transition-colors ${
        isActive
          ? 'bg-white/[0.04] border-primary-500/50'
          : 'bg-white/[0.02] border-white/[0.04] hover:border-primary-500/30'
      }`}
    >
      <div className="font-display text-sm text-text-primary">{identity.display_name}</div>
      <div className="text-[10px] text-text-muted/60 font-mono mt-0.5">
        {identity.appearance_preset_id}
      </div>
    </button>
  );
}

export default function IdentitySelector({ client, onNavigateCreate }: IdentitySelectorProps) {
  const { identity: activeIdentity, setIdentity } = useIdentity();

  const [identities, setIdentities] = useState<CompanionIdentity[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);

    client
      .listIdentities()
      .then((result) => {
        if (!cancelled) {
          setIdentities(result);
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          const message = err instanceof Error ? err.message : 'Failed to load identities';
          setError(message);
          setLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [client]);

  const handleSelect = useCallback(
    (identity: CompanionIdentity) => {
      setIdentity(identity);
    },
    [setIdentity],
  );

  if (loading) {
    return (
      <div className="bg-white/[0.02] border border-white/[0.04] rounded-2xl p-4">
        <div className="text-sm text-text-muted/60 font-body">Loading companions...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="bg-white/[0.02] border border-white/[0.04] rounded-2xl p-4">
        <div className="text-sm text-error font-body">{error}</div>
      </div>
    );
  }

  return (
    <div>
      <div className="text-[10px] text-text-muted/70 uppercase tracking-wider mb-2 font-display">
        Companion
      </div>

      {identities.length === 0 ? (
        <div className="bg-white/[0.02] border border-white/[0.04] rounded-2xl p-4">
          <div className="text-sm text-text-muted font-body">No companions saved yet</div>
        </div>
      ) : (
        <div className="space-y-1.5">
          {identities.map((id) => (
            <IdentityCard
              key={id.identity_id}
              identity={id}
              isActive={activeIdentity?.identity_id === id.identity_id}
              onSelect={() => handleSelect(id)}
            />
          ))}
        </div>
      )}

      {onNavigateCreate && (
        <button
          type="button"
          onClick={onNavigateCreate}
          className="mt-3 text-[10px] text-primary-500 hover:text-primary-300 transition-colors tracking-wider uppercase font-display"
        >
          + Create New Companion
        </button>
      )}
    </div>
  );
}
