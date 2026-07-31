import { type ReactNode } from 'react';

export default function AppShell({
  pipeline,
  guardian,
  input,
}: {
  pipeline: ReactNode;
  guardian: ReactNode;
  input: ReactNode;
}) {
  return (
    <div className="relative z-10 w-full h-full flex flex-col">
      <header className="flex-shrink-0 px-6 pt-4 pb-2 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <div className="w-8 h-8 rounded-lg bg-primary-500/20 border border-primary-500/30 flex items-center justify-center">
            <div className="w-3 h-3 rounded-full bg-primary-500 shadow-glow-sm" />
          </div>
          <h1 className="font-display text-sm tracking-[0.3em] text-primary-300/70 uppercase">
            Aethel Forge
          </h1>
        </div>
      </header>

      <main className="flex-1 flex gap-4 px-4 pb-4 min-h-0">
        <div className="w-[55%] min-w-0 flex flex-col">
          {pipeline}
        </div>
        <div className="flex-1 min-w-0 flex flex-col">
          {guardian}
        </div>
      </main>

      <footer className="flex-shrink-0 px-4 pb-4">
        {input}
      </footer>
    </div>
  );
}
