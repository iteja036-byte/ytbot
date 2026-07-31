# YTBot — AI Creative OS

## Design System & Architecture

---

## 1. UX Concept

### The Feeling

The user is not "running a script." They are commanding a **living AI operating system** — a futuristic creative forge where an AI Guardian watches over the creation of video content from idea to publication.

The UI bridges three emotional arcs:

| Phase | Emotion | Visual Language |
|-------|---------|-----------------|
| **Idle / Input** | Anticipation, power | Dark calm — the Guardian rests, the forge is dark. Ambient particles drift. |
| **Pipeline Running** | Focus, progress, wonder | Each stage lights up the forge. The Guardian speaks, explains, reacts. Background evolves from deep space → warm creation → fiery completion. |
| **Completion** | Triumph, cinematic release | Full-screen celebratory sequence. Guardian stands. Particles erupt. Light washes over everything. |

### The AI Guardian

An original **Aethel** — a mysterious humanoid-machine hybrid entity. Aethel is the soul of the forge. Features:

- **Appearance**: Ethereal crystalline humanoid with segmented armor plates, glowing spectral energy core, and a trailing particle cloak. Gender-ambiguous. Face is a smooth white mask with a single pulsing luminous slit (the "eye"). Armor shards float around the body.
- **Posture changes**: Cross-legged meditative idle → Stands and speaks during stages → Arms-wide triumphant pose on completion
- **Emotional expressions** (through the eye slit, particle effects, and subtle body shifts):
  - *Calm* — slow pulse, closed stance
  - *Focused* — eye slit narrows, particles sharpen
  - *Energized* — faster pulse, armor shards orbit faster
  - *Celebrating* — full glow, particles erupt, shards spread wide

### User Journey

```
[OPEN APP]           → Guardian meditates in dark forge
[ENTER PROMPT]       → Guardian opens eye, acknowledges
[PRESS CREATE]       → Guardian rises, forge ignites
  ↓
  PLANNER            → Guardian: "Analyzing your idea..." — environment shifts blue
  RESEARCH           → Guardian: "Gathering intelligence..." — data particles swirl
  SCRIPT             → Guardian: "Crafting the narrative..." — text glyphs float up
  ASSETS             → Guardian: "Hunting for visuals..." — images flash in/out
  VOICEOVER          → Guardian: "Breathing life into words..." — sound waves ripple
  VIDEO GENERATION   → Guardian: "Forging the timeline..." — frame stacks build
  SUBTITLES          → Guardian: "Inscribing the words..." — text aligns
  THUMBNAIL          → Guardian: "Capturing the essence..." — golden frame freezes
  METADATA           → Guardian: "Optimizing discovery..." — tags orbit
  UPLOAD             → Guardian: "Launching into the world..." — rocket particles
  NOTIFICATION       → Guardian: "It is done." — epic completion
  ↓
[COMPLETION]         → Cinematic sequence, show video URL, offer to start again
```

---

## 2. Design System

### Color Palette

```yaml
# Core
surface-dark:       #0a0a0f      # Deepest void — main background
surface-mid:        #12121a      # Panel surfaces
surface-light:      #1a1a2e      # Elevated surfaces
surface-glass:      rgba(18, 18, 30, 0.6)  # Glassmorphism

# Primary (Cyan-Teal)
primary-900:        #0a1628
primary-700:        #0f3460
primary-500:        #00d4ff      # Main accent — neon cyan
primary-300:        #66e6ff
primary-100:        #ccf5ff

# Secondary (Violet-Pink)
accent-700:         #1a0a2e
accent-500:         #7c3aed      # Purple
accent-300:         #a78bfa
accent-100:         #ddd6fe

# Tertiary (Amber-Gold)
tertiary-500:       #f59e0b
tertiary-300:       #fcd34d

# Semantic
success:            #10b981      # Stage completed
warning:            #f59e0b      # Retry / warning
error:              #ef4444      # Stage failed
info:               #3b82f6      # Checkpoint

# Text
text-primary:       #f1f5f9
text-secondary:     #94a3b8
text-muted:         #475569
```

### Typography

```yaml
font-display:   "Orbitron"      # Headings, stage names, futuristic UI
font-mono:      "JetBrains Mono" # Code, timing data, logs
font-body:      "Inter"          # Descriptions, messages

# Scale
text-xs:    0.75rem    # 12px — timestamps, metadata
text-sm:    0.875rem   # 14px — body, descriptions
text-base:  1rem       # 16px — standard text
text-lg:    1.125rem   # 18px — emphasized
text-xl:    1.25rem    # 20px — sub-headings
text-2xl:   1.5rem     # 24px — stage names
text-3xl:   1.875rem   # 30px — guardian speech
text-4xl:   2.25rem    # 36px — section titles
text-5xl:   3rem       # 48px — hero
text-6xl:   3.75rem    # 60px — completion
```

### Spacing & Sizing

```yaml
space-1:    0.25rem
space-2:    0.5rem
space-3:    0.75rem
space-4:    1rem
space-6:    1.5rem
space-8:    2rem
space-12:   3rem
space-16:   4rem
space-20:   5rem
space-24:   6rem

# Glassmorphism
blur:       16px    # backdrop-blur for glass panels
opacity:    0.6     # background opacity for glass
border:     rgba(255,255,255,0.08)  # glass border
```

### Shadows & Glows

```yaml
glow-sm:    0 0 8px    rgba(0, 212, 255, 0.3)
glow-md:    0 0 16px   rgba(0, 212, 255, 0.4)
glow-lg:    0 0 32px   rgba(0, 212, 255, 0.5)
glow-xl:    0 0 64px   rgba(0, 212, 255, 0.6)

drop-shadow-sm:   0 2px 4px  rgba(0,0,0,0.4)
drop-shadow-md:   0 4px 12px rgba(0,0,0,0.5)
drop-shadow-lg:   0 8px 32px rgba(0,0,0,0.6)
```

---

## 3. Component Architecture

### Directory Structure

```
app/ui/
├── index.html
├── package.json
├── tsconfig.json
├── tailwind.config.ts
├── vite.config.ts
├── src/
│   ├── main.tsx                    # Entry point
│   ├── App.tsx                     # Root orchestrator
│   ├── index.css                   # Global styles, Tailwind, fonts, animations
│   │
│   ├── core/
│   │   ├── types.ts                # All TypeScript interfaces matching Python backend
│   │   ├── pipeline-store.ts       # Zustand store — all pipeline state
│   │   └── websocket.ts            # Connection manager (WebSocket / SSE / polling)
│   │
│   ├── components/
│   │   ├── layout/
│   │   │   ├── AppShell.tsx         # Root layout — background, grid
│   │   │   ├── Background3D.tsx     # R3F — dynamic space/forge environment
│   │   │   └── ParticleField.tsx    # R3F — ambient particle system
│   │   │
│   │   ├── guardian/
│   │   │   ├── GuardianContainer.tsx # Positioning, entrance/exit animations
│   │   │   ├── GuardianModel.tsx     # R3F — the 3D Aethel character
│   │   │   ├── GuardianSpeech.tsx    # Speech bubble with typewriter text
│   │   │   └── GuardianEffects.tsx   # Eye glow, armor shards, particle cloak
│   │   │
│   │   ├── pipeline/
│   │   │   ├── PipelineVisualizer.tsx # Main pipeline DAG visualization
│   │   │   ├── StageNode.tsx          # Individual stage card with status
│   │   │   ├── StageConnector.tsx     # Animated arrow/flow between stages
│   │   │   ├── StageIcon.tsx          # Per-stage icon component
│   │   │   └── NodeTooltip.tsx        # Hover detail for stages
│   │   │
│   │   ├── dashboard/
│   │   │   ├── DashboardPanel.tsx     # Right-side info panel
│   │   │   ├── StageOutput.tsx        # Shows current stage's output data
│   │   │   ├── ProgressBar.tsx        # Global progress with glow
│   │   │   ├── Timeline.tsx           # Stage timing waterfall
│   │   │   └── MetricsPanel.tsx       # Stats, durations, errors
│   │   │
│   │   ├── input/
│   │   │   ├── PromptInput.tsx        # Main text input with cosmic styling
│   │   │   ├── StartButton.tsx        # Create button with particle burst
│   │   │   └── ConfigDrawer.tsx       # Settings drawer (API keys, model, etc.)
│   │   │
│   │   └── effects/
│   │       ├── CompletionSequence.tsx  # Epic full-screen completion cinematic
│   │       ├── GlowBorder.tsx          # Animated gradient border wrapper
│   │       ├── ScanLine.tsx            # CRT scan-line overlay
│   │       ├── GridOverlay.tsx         # Perspective grid on background
│   │       └── ScreenShader.tsx        # Post-processing effects via R3F
│   │
│   ├── hooks/
│   │   ├── usePipelineSocket.ts        # WebSocket connection lifecycle
│   │   ├── useGuardianAnimations.ts    # Guardian state → animation mapping
│   │   ├── useBackgroundEvolution.ts   # Background color/effects → stage
│   │   └── useTypewriter.ts            # Character-by-character speech
│   │
│   └── lib/
│       ├── animations.ts              # Shared animation variants (Framer Motion)
│       ├── utils.ts                   # Formatting, timing, class merge
│       └── constants.ts               # Stage names, colors, timing configs
│
└── public/
    └── fonts/                         # Orbitron, JetBrains Mono, Inter
```

### Component Tree

```
<App>
  <Background3D />                    ← R3F Canvas — always rendered
  <ParticleField />                   ← R3F Canvas — ambient particles
  <AppShell>
    <header>
      <Logo />                        ← "AETHEL FORGE" with glowing text
      <StageIndicator />              ← "Stage 4/11 — Assets"
      <ProgressBar />                 ← Global progress
    </header>

    <main>
      <PipelineVisualizer>            ← Left 60%
        <StageNode /> × 11           ← Connected nodes
        <StageConnector /> × 10      ← Animated arrows
      </PipelineVisualizer>

      <DashboardPanel>                ← Right 40%
        <GuardianContainer>
          <GuardianModel />          ← R3F — character
          <GuardianSpeech />         ← Speech bubble
        </GuardianContainer>
        <StageOutput />              ← Current stage data
        <MetricsPanel />             ← Timing breakdown
      </DashboardPanel>
    </main>

    <PromptInput />                   ← Bottom bar
    <StartButton />
  </AppShell>
  <CompletionSequence />             ← Overlay — shown on finish
</App>
```

---

## 4. Screen Wireframes

### Wireframe A — Idle State (pre-pipeline)

```
┌─────────────────────────────────────────────────────┐
│  ⚡ AETHEL FORGE                           v1.0    │
│  ─────────────────────────────────────────────────   │
│                                                      │
│  ┌──────────────────────────┐  ┌──────────────────┐ │
│  │                          │  │                  │ │
│  │                          │  │    [Guardian]    │ │
│  │    Pipeline Grid         │  │   Meditating     │ │
│  │    (all nodes dim,       │  │   Dark silhouette│ │
│  │     no connections)      │  │   Slow pulse     │ │
│  │                          │  │                  │ │
│  │                          │  │  "Awaiting your  │ │
│  │                          │  │   command..."    │ │
│  │                          │  │                  │ │
│  └──────────────────────────┘  └──────────────────┘ │
│                                                      │
│  ┌──────────────────────────────────────────────────┐│
│  │  Enter your video idea...              [CREATE] ││
│  └──────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────┘
```

### Wireframe B — Running State

```
┌─────────────────────────────────────────────────────┐
│  ⚡ AETHEL FORGE            STAGE 4/11 · ASSETS  68%│
│  ────────────────────────────────────────────────────│
│                                                      │
│  ┌──────────────────────────┐  ┌──────────────────┐ │
│  │  [●] Planner             │  │   ╔═══════════╗  │ │
│  │   ╲                     │  │   ║  [AETHEL]  ║  │ │
│  │    ↓                     │  │   ╚═══════════╝  │ │
│  │  [●] Research            │  │                  │ │
│  │   ╲                     │  │  "Hunting for    │ │
│  │    ↓                     │  │   the perfect    │ │
│  │  [●] Script              │  │   visuals..."    │ │
│  │   ╲                     │  │   ─────────────   │ │
│  │    ↓                     │  │                   │ │
│  │  [▶] ASSETS (current)    │  │  Assets:         │ │
│  │   ╲    pulsing           │  │  Images: 24      │ │
│  │    ↓                     │  │  Clips:   6       │ │
│  │  [ ] Voiceover           │  │  Audio: pending  │ │
│  │  [ ] Video               │  │                   │ │
│  │  [ ] Subtitles           │  │  ═══════════════  │ │
│  │  [ ] Thumbnail           │  │                   │ │
│  │  [ ] Metadata            │  │  Stage Timing     │ │
│  │  [ ] Upload              │  │  Planner  1.2s   │ │
│  │  [ ] Notify              │  │  Research 2.1s   │ │
│  │                          │  │  Script   3.4s   │ │
│  └──────────────────────────┘  └──────────────────┘ │
│                                                      │
│  ┌──────────────────────────────────────────────────┐│
│  │  "How to make quantum coffee — a deep dive..."   ││
│  └──────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────┘
```

### Wireframe C — Completion State

```
┌─────────────────────────────────────────────────────┐
│                                     ★ EPIC ★       │
│                  COMPLETION SEQUENCE                │
│                                                      │
│             ╔═══════════════════════╗               │
│             ║                       ║               │
│             ║   [AETHEL]            ║               │
│             ║   Triumphant pose     ║               │
│             ║   Full glow           ║               │
│             ║   Particles erupt     ║               │
│             ║                       ║               │
│             ╚═══════════════════════╝               │
│                                                      │
│         ◉ VIDEO CREATED SUCCESSFULLY ◉             │
│                                                      │
│    "Your creation has been launched into            │
│     the world. The forge is pleased."               │
│                                                      │
│    ┌─────────────────────────────────────┐          │
│    │  https://youtube.com/watch?v=...    │  [COPY] │
│    └─────────────────────────────────────┘          │
│                                                      │
│           [  CREATE ANOTHER  ]                       │
│                                                      │
│              confetti particles                      │
└─────────────────────────────────────────────────────┘
```

---

## 5. Animation System

### Animation Tiers

| Tier | Description | Examples | Performance |
|------|-------------|----------|-------------|
| **T1 — Micro** | Sub-component, <300ms | Button press, glow pulse, icon swap | CSS transitions |
| **T2 — Component** | Element-level, 300-800ms | Stage node enter/exit, speech bubble, progress bar | Framer Motion |
| **T3 — Scene** | Full layout, 800-2000ms | Stage transition, guardian stance change, background evolution | Framer Motion + R3F |
| **T4 — Cinematic** | Full screen, 2-5s | Completion sequence, error crisis | R3F + post-processing |

### Stage Node State Animations

```
PENDING:    Dim, no glow, static
  → hover:  Subtle pulse (T1)
RUNNING:    Bright border, pulsing glow, scale 1.02 (T2)
  → icon:   Spinning/breathing animation
COMPLETED:  Fill with success color, checkmark appears (T2)
  → glow:   Fades from bright to ambient success glow
FAILED:     Red flash, shake (T2)
  → border: Flowing red border animation
SKIPPED:    Grey out with diagonal line (T1)
```

### Stage Connector Animations

```
IDLE:       Dim dashed line
RUNNING:    Bright solid line — glow flows from source → target (like a progress bar)
  → particle:  Small dots travel along the line
COMPLETED:  Solid bright line — success color
```

### Guardian Animation State Machine

```
IDLE ──────────────────────────────────────────┐
  │ meditation pose, slow float                │
  │ eye: slow pulse 2s cycle                   │
  │ particles: calm drift                      │
  ↓ prompt entered                             │
ACKNOWLEDGE ───────────────────────────────────│
  │ eye snaps open, quick glow flash           │
  │ particles: quick expansion then settle     │
  │ duration: 0.5s                             │
  ↓ create pressed                             │
ACTIVE ────────────────────────────────────────│
  │ rises to standing position                 │
  │ armor shards assemble                      │
  │ eye: sharp pulse 0.8s cycle               │
  │ particles: focused orbit                   │
  ↓ each stage transition                      │
SPEAKING ──────────────────────────────────────│
  │ speech bubble appears                      │
  │ text appears character by character        │
  │ eye: synchronized with speech emphasis     │
  │ particles: form words briefly              │
  ↓ stage complete                             │
REACT ─────────────────────────────────────────│
  │ positive: nod, glow brightens              │
  │ negative: tilt, glow dims                  │
  │ retry: shake, re-focus                     │
  │ duration: 0.3s                             │
  ↓ pipeline complete                          │
TRIUMPH ───────────────────────────────────────│
  │ arms spread, full vertical stance          │
  │ eye: max brightness, expanding pulses      │
  │ armor shards: burst outward                │
  │ particles: full eruption                   │
  │ background: white/gold light wash          │
  │ duration: 3s                               │
  ↓ user clicks "create another"               │
RETURN ────────────────────────────────────────│
  │ transition back to IDLE (1s)               │
```

### Background Evolution

The R3F background environment transitions through phases matching the pipeline:

```
PHASE 0 (Idle):      Deep space — dark navy/black, distant stars, cold
PHASE 1 (Plan):      Nebula forming — blue-purple swirls emerge
PHASE 2 (Research):  Data streams — cyan data particles flow
PHASE 3 (Script):    Glyph field — floating text characters in amber
PHASE 4 (Assets):    Image vortex — rectangle shapes orbit
PHASE 5 (Voiceover): Audio waves — sinusoidal ripples in teal
PHASE 6 (Video):     Frame stack — layered rectangles build up
PHASE 7 (Subtitles): Text alignment — lines of light snap into rows
PHASE 8 (Thumbnail): Golden freeze — amber frame glow
PHASE 9 (Metadata):  Tag orbit — small glowing tags circle
PHASE 10 (Upload):   Launch — upward particle stream, warm orange
PHASE 11 (Done):     Eruption — full-spectrum light, white/gold
```

Each transition is a 2-second cross-fade between phases, implemented as R3F shader uniforms or Three.js color/position lerps.

### Transition Curves

```yaml
default:    cubic-bezier(0.4, 0, 0.2, 1)     # Standard ease-out
emphatic:   cubic-bezier(0.34, 1.56, 0.64, 1) # Overshoot — for celebrations
snappy:     cubic-bezier(0.0, 0.0, 0.2, 1)    # Quick — for micro-interactions
smooth:     cubic-bezier(0.45, 0, 0.55, 1)    # Ease-in-out — for transitions
```

### Performance Strategy

- **R3F Canvas**: Renders at 30fps throttled for background/guardian, or dynamic quality scaling
- **DOM layers**: Framer Motion uses GPU compositing via `transform` and `opacity` only
- **Particle count**: Ambient: 500 particles → Active: 200 particles (reduce during stage transitions)
- **Post-processing**: Only enabled during Completion Sequence (bloom + chromatic aberration)
- **IntersectionObserver**: Components off-screen don't render
- **`will-change`**: Applied only during active animations, removed afterward

---

## 6. Tech Stack & Configuration

```yaml
runtime:    Node 20+, Bun (for speed)
framework:  React 18 + TypeScript 5
bundler:    Vite 6
styling:    TailwindCSS v4
3D:         @react-three/fiber, @react-three/drei, three.js
animation:  framer-motion
state:      zustand
forms:      react-hook-form + zod
icons:      lucide-react (minimal), custom SVG sprites
fonts:      @fontsource/orbitron, @fontsource/jetbrains-mono, @fontsource/inter
```

### Zustand Store Shape

```typescript
interface PipelineStore {
  // Connection
  status: 'disconnected' | 'connecting' | 'connected';
  connect: () => void;
  disconnect: () => void;

  // Runtime
  phase: 'idle' | 'running' | 'completed' | 'failed';
  currentStage: string | null;
  completedStages: string[];
  stageStatuses: Record<string, StageStatus>;
  stageDurations: Record<string, number>;
  progress: number; // 0-100

  // Outputs
  prompt: string;
  plan: ProductionPlan | null;
  script: ScriptResult | null;
  assets: AssetManifest | null;
  video: VideoManifest | null;
  metadata: MetadataResult | null;
  upload: UploadResult | null;

  // Guardian
  guardianMood: 'idle' | 'acknowledge' | 'speaking' | 'react_positive' | 'react_negative' | 'triumph';
  guardianMessage: string;

  // Actions
  setPrompt: (p: string) => void;
  startPipeline: () => void;
  handleEvent: (e: PipelineEvent) => void;
  reset: () => void;
}
```

---

## 7. Implementation Roadmap

```
Sprint 1 — Scaffold
├── Vite + React + TS + Tailwind setup
├── Zustand store with mock data
├── Layout shell (AppShell, Background3D)
├── Particle field (R3F)
├── PipelineVisualizer with 11 static StageNodes
└── Basic PromptInput + StartButton

Sprint 2 — Pipeline Visualization
├── StageNode animations (pending→running→complete→fail)
├── StageConnector flow animation
├── ProgressBar with glow
├── Stage icon system
└── NodeTooltip with stage details

Sprint 3 — AI Guardian
├── GuardianModel (R3F — low-poly crystalline humanoid)
├── Guardian speech bubble with typewriter
├── State machine (idle → active → speaking → triumph)
├── Eye glow effect
└── Armor shard particles

Sprint 4 — Background & Environment
├── Phase-based background evolution
├── Per-phase particle systems
├── Smooth transition between phases
└── ScreenShader for post-processing

Sprint 5 — Dashboard & Data
├── StageOutput panels (per-stage data display)
├── MetricsPanel (timing, errors, retries)
├── Timeline waterfall chart
└── ConfigDrawer (settings)

Sprint 6 — Completion & Polish
├── CompletionSequence (epic cinematic)
├── Error/failure animations
├── Performance optimization
├── Responsive layout
└── Integration with real backend events
```
