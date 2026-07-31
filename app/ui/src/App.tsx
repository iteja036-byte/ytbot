import Background3D from './components/background/Background3D';
import AppShell from './components/layout/AppShell';
import PipelineVisualizer from './components/pipeline/PipelineVisualizer';
import Guardian from './components/guardian/Guardian';
import PromptInput from './components/input/PromptInput';
import CompletionSequence from './components/effects/CompletionSequence';
import { IdentityClient } from './api/identityClient';

interface AppProps {
  identityClient?: IdentityClient;
}

export default function App({ identityClient }: AppProps) {
  return (
    <>
      <Background3D />

      <div className="scan-line" />
      <div className="grain" />

      <AppShell
        pipeline={<PipelineVisualizer />}
        guardian={<Guardian identityClient={identityClient} />}
        input={<PromptInput />}
      />

      <CompletionSequence />
    </>
  );
}
