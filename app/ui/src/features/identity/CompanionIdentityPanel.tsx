import { useState } from 'react';
import { IdentityClient } from '../../api/identityClient';
import IdentitySelector from './IdentitySelector';
import CompanionWizard from './CompanionWizard';

export interface CompanionIdentityPanelProps {
  client: IdentityClient;
}

export default function CompanionIdentityPanel({ client }: CompanionIdentityPanelProps) {
  const [creating, setCreating] = useState(false);

  if (creating) {
    return (
      <CompanionWizard
        client={client}
        onComplete={() => setCreating(false)}
        onCancel={() => setCreating(false)}
      />
    );
  }

  return (
    <IdentitySelector
      client={client}
      onNavigateCreate={() => setCreating(true)}
    />
  );
}
