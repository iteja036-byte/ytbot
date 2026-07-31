import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { IdentityProvider } from './api/IdentityContext';
import { IdentityClient } from './api/identityClient';
import './index.css';

const IDENTITY_API_BASE_URL = 'http://localhost:8768';
const identityClient = new IdentityClient(IDENTITY_API_BASE_URL);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <IdentityProvider client={identityClient}>
      <App identityClient={identityClient} />
    </IdentityProvider>
  </StrictMode>,
);
