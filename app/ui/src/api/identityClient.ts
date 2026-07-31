// ---------------------------------------------------------------------------
// IdentityClient — HTTP client for the backend Identity REST API
//
// Uses the native `fetch` API (available in browser + Node 18+).  Accepts
// an optional custom fetch function for testing or alternative runtimes.
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Public types
// ---------------------------------------------------------------------------

export interface CompanionIdentity {
  identity_id: string;
  display_name: string;
  appearance_preset_id: string;
  voice_config_id: string;
}

export interface CreateIdentityPayload {
  identity_id: string;
  display_name: string;
  appearance_preset_id: string;
  voice_config_id: string;
}

export interface UpdateIdentityPayload {
  display_name: string;
  appearance_preset_id: string;
  voice_config_id: string;
}

// ---------------------------------------------------------------------------
// Error type
// ---------------------------------------------------------------------------

export class IdentityApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly body?: unknown,
  ) {
    super(message);
    this.name = 'IdentityApiError';
  }
}

// ---------------------------------------------------------------------------
// Client
// ---------------------------------------------------------------------------

export class IdentityClient {
  private baseUrl: string;
  private fetch: typeof globalThis.fetch;

  constructor(baseUrl: string, fetchFn?: typeof globalThis.fetch) {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
    this.fetch = fetchFn ?? globalThis.fetch.bind(globalThis);
  }

  async createIdentity(payload: CreateIdentityPayload): Promise<CompanionIdentity> {
    const resp = await this.fetch(`${this.baseUrl}/api/identities`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      throw await this._toError(resp);
    }
    return resp.json() as Promise<CompanionIdentity>;
  }

  async getIdentity(identityId: string): Promise<CompanionIdentity | null> {
    const resp = await this.fetch(
      `${this.baseUrl}/api/identities/${encodeURIComponent(identityId)}`,
    );
    if (resp.status === 404) return null;
    if (!resp.ok) {
      throw await this._toError(resp);
    }
    return resp.json() as Promise<CompanionIdentity>;
  }

  async updateIdentity(
    identityId: string,
    payload: UpdateIdentityPayload,
  ): Promise<CompanionIdentity> {
    const resp = await this.fetch(
      `${this.baseUrl}/api/identities/${encodeURIComponent(identityId)}`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      },
    );
    if (!resp.ok) {
      throw await this._toError(resp);
    }
    return resp.json() as Promise<CompanionIdentity>;
  }

  async deleteIdentity(identityId: string): Promise<void> {
    const resp = await this.fetch(
      `${this.baseUrl}/api/identities/${encodeURIComponent(identityId)}`,
      { method: 'DELETE' },
    );
    if (!resp.ok) {
      throw await this._toError(resp);
    }
  }

  async listIdentities(): Promise<CompanionIdentity[]> {
    const resp = await this.fetch(`${this.baseUrl}/api/identities`);
    if (!resp.ok) {
      throw await this._toError(resp);
    }
    return resp.json() as Promise<CompanionIdentity[]>;
  }

  // -- internal helpers ----------------------------------------------------

  private async _toError(resp: Response): Promise<IdentityApiError> {
    let body: unknown;
    try {
      body = await resp.text();
    } catch {
      body = undefined;
    }
    return new IdentityApiError(resp.status, `${resp.status} ${resp.statusText}`, body);
  }
}
