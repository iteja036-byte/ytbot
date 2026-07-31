import { createContext, useContext, useState, useCallback, useRef } from 'react';
import type { ReactNode } from 'react';
import type { CompanionIdentity } from './identityClient';
import { IdentityClient } from './identityClient';

export interface IdentityContextValue {
  identity: CompanionIdentity | null;
  loading: boolean;
  error: string | null;
  loadIdentity: (identityId: string) => Promise<void>;
  setIdentity: (identity: CompanionIdentity | null) => void;
  refreshIdentity: () => Promise<void>;
  clearIdentity: () => void;
}

const IdentityContext = createContext<IdentityContextValue | null>(null);

export interface IdentityProviderProps {
  client: IdentityClient;
  children: ReactNode;
}

export function IdentityProvider({ client, children }: IdentityProviderProps) {
  const [identity, setIdentityState] = useState<CompanionIdentity | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const currentIdRef = useRef<string | null>(null);

  const setIdentity = useCallback((id: CompanionIdentity | null) => {
    setIdentityState(id);
    currentIdRef.current = id?.identity_id ?? null;
    setError(null);
  }, []);

  const loadIdentity = useCallback(async (identityId: string) => {
    setLoading(true);
    setError(null);
    currentIdRef.current = identityId;
    try {
      const result = await client.getIdentity(identityId);
      if (result === null) {
        setIdentityState(null);
        setError(`Identity "${identityId}" not found`);
      } else {
        setIdentityState(result);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to load identity';
      setError(message);
      setIdentityState(null);
    } finally {
      setLoading(false);
    }
  }, [client]);

  const refreshIdentity = useCallback(async () => {
    const id = currentIdRef.current;
    if (!id) return;
    await loadIdentity(id);
  }, [loadIdentity]);

  const clearIdentity = useCallback(() => {
    setIdentityState(null);
    currentIdRef.current = null;
    setError(null);
  }, []);

  return (
    <IdentityContext.Provider
      value={{ identity, loading, error, loadIdentity, setIdentity, refreshIdentity, clearIdentity }}
    >
      {children}
    </IdentityContext.Provider>
  );
}

export function useIdentity(): IdentityContextValue {
  const ctx = useContext(IdentityContext);
  if (!ctx) {
    throw new Error('useIdentity must be used within an IdentityProvider');
  }
  return ctx;
}
