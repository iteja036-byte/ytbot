import Guardian from './components/guardian/Guardian';
import PromptInput from './components/input/PromptInput';
import CompletionSequence from './components/effects/CompletionSequence';
import { IdentityClient } from './api/identityClient';

interface AppProps {
  identityClient?: IdentityClient;
}

export default function App({ identityClient }: AppProps) {
  return (
    <div className="app-shell bg-black text-white min-h-screen w-screen overflow-hidden">
      <Guardian />
      <PromptInput />
      <CompletionSequence />
    </div>
  );
}
