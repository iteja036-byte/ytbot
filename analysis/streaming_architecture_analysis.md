# Real-Time Streaming Architecture Analysis

## Objective

Map the complete data conduit from backend event emission through FastAPI streaming
routes to React/Zustand consumption, identifying every component that will consume
EventV1 payloads and SceneContract metadata.

---

## A. Real-Time Data Conduit Graph

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│                           PRODUCER LAYER (backend thread)                         │
│                                                                                   │
│  subprocess stdout  ──►  PipelineEvent.to_dict()                                 │
│  (LOG_LINE)                 │                                                     │
│                             │ event_queue.put(dict)                               │
│  lifecycle events      ────┘                                                     │
│  (STAGE_STARTED,                                                                  │
│   STAGE_COMPLETED,                                                                │
│   STAGE_FAILED,                                                                   │
│   PIPELINE_COMPLETED,                                                             │
│   PIPELINE_FAILED)                                                                │
└─────────────────────────┬────────────────────────────────────────────────────────┘
                          │ thread-safe queue.Queue
                          ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                       FASTAPI STREAMING ROUTES (port 8769)                        │
│                                                                                   │
│  ┌─ GET /api/pipeline/{id}/stream ─────────────────────────────────────────┐     │
│  │  SSE | media_type: text/event-stream                                     │     │
│  │  Reads: q.get(timeout=2)                                                 │     │
│  │  Transforms: dict → PipelineEvent → EventV1 → json.dumps()              │     │
│  │  Emits:  data: {"schema_version":"1.0","event_type":"stage.started"...}  │     │
│  │  Heartbeat: ": heartbeat\n\n" every 2s when idle                         │     │
│  │  Termination: on PIPELINE_COMPLETED or PIPELINE_FAILED event             │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
│                                                                                   │
│  ┌─ WS /ws/pipeline ───────────────────────────────────────────────────────┐     │
│  │  WebSocket | client sends {"execution_id":"..."} to subscribe            │     │
│  │  Reads: loop.run_in_executor(None, q.get, True, 2)                       │     │
│  │  Transforms: dict → PipelineEvent → EventV1 → send_json()               │     │
│  │  Emits:  {"schema_version":"1.0","event_type":"log.line","message":...}  │     │
│  │  Termination: on PIPELINE_COMPLETED or PIPELINE_FAILED event             │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
└─────────────────────────┬────────────────────────────────────────────────────────┘
                          │ network
                          ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                    NETWORK CONNECTION GATE (React frontend)                        │
│                                                                                   │
│  ┌─ core/api/pipelineClient.ts (lines 73-97) ───────────────────────────────┐     │
│  │  SSE EventSource to http://localhost:8769/api/pipeline/{id}/stream        │     │
│  │  eventSource.onmessage = (msg) => { const ev = JSON.parse(msg.data); }    │     │
│  │  Closes on pipeline.completed / pipeline.failed                           │     │
│  │  Returns cleanup: () => eventSource.close()                               │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
│                                                                                   │
│  ┌─ core/use-presence.ts (lines 152-323) ──────────────────────────────────┐     │
│  │  WebSocket to ws://localhost:8766/stream/presence                          │     │
│  │  new WebSocket(url) + exponential backoff reconnect                        │     │
│  │  Filters on envelope.type === "presence.state"                            │     │
│  │  Independent of SSE stream (two separate channels)                        │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
└─────────────────────────┬────────────────────────────────────────────────────────┘
                          │ EventV1 dicts
                          ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                     ZUSTAND EVENT STORE (core/store.ts)                           │
│                                                                                   │
│  startPipeline() calls client.streamEvents(execId, callback)                      │
│  callback receives parsed EventV1 object, switches on event.event_type:           │
│                                                                                   │
│  ┌─ Event Type ─────────────┬─ Store Mutation ───────────────────────────────┐   │
│  │ stage.started            │ currentStage = event.stage                      │   │
│  │                          │ stages[id] = { status: "running" }              │   │
│  │                          │ guardianMood = "listening"                      │   │
│  ├──────────────────────────┼────────────────────────────────────────────────┤   │
│  │ stage.completed          │ completedStages.push(event.stage)               │   │
│  │                          │ stages[id] = { status, duration }              │   │
│  │                          │ progress recalculated                           │   │
│  ├──────────────────────────┼────────────────────────────────────────────────┤   │
│  │ stage.failed             │ stages[id] = { status: "failed", error }       │   │
│  ├──────────────────────────┼────────────────────────────────────────────────┤   │
│  │ log.line                 │ logEntries.push({ timestamp, message,           │   │
│  │                          │   level: severityToLevel(event.severity),       │   │
│  │                          │   stage: event.stage })                         │   │
│  ├──────────────────────────┼────────────────────────────────────────────────┤   │
│  │ stage.skipped            │ stages[id] = { status: "skipped" }             │   │
│  ├──────────────────────────┼────────────────────────────────────────────────┤   │
│  │ pipeline.completed       │ phase = "completed" (after status fetch)       │   │
│  │ pipeline.failed          │ phase = "failed" (after status fetch)          │   │
│  └──────────────────────────┴────────────────────────────────────────────────┘   │
│                                                                                   │
│  Raw entries capped at MAX_LOG_ENTRIES (hardcoded in usePipelineLogs.ts)          │
│  Store is the SINGLE SOURCE OF TRUTH for all pipeline UI state                   │
└─────────────────────────┬────────────────────────────────────────────────────────┘
                          │ derived state
                          ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                     PRESENTATION LAYER (React components)                         │
│                                                                                   │
│  ┌─ components/pipeline/LogViewer.tsx ──────────────────────────────────────┐     │
│  │  Consumes usePipelineLogs() → { logEntries, terminalLines, ... }           │     │
│  │  Renders: [HH:MM:SS] [STAGE_TAG] message                                    │     │
│  │  Color-coded by level: error=red, warn=amber, else=light                    │     │
│  │  Auto-scroll to bottom via ref                                              │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
│                                                                                   │
│  ┌─ components/pipeline/PipelineVisualizer.tsx ────────────────────────────┐     │
│  │  Consumes store directly: stages, phase, completedStages                 │     │
│  │  Maps STAGES[] to StageNode + StageConnector components                  │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
│                                                                                   │
│  ┌─ components/pipeline/StageNode.tsx ─────────────────────────────────────┐     │
│  │  Animated status card (framer-motion)                                    │     │
│  │  Icon: CheckCircle2 / XCircle / SkipForward / spinning Loader2          │     │
│  │  Pulsing border when running                                             │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
│                                                                                   │
│  ┌─ components/dashboard/DashboardPanel.tsx ───────────────────────────────┐     │
│  │  Animated progress bar, current stage output, stage timing history       │     │
│  └──────────────────────────────────────────────────────────────────────────┘     │
└──────────────────────────────────────────────────────────────────────────────────┘
```

---

## B. Stream Target Categorization

### 1. Confirmed Stream Endpoints

| Endpoint | Type | File | Line | Media Type | Format Emitted |
|----------|------|------|------|-----------|----------------|
| `GET /api/pipeline/{execution_id}/stream` | SSE | `app/main.py` | 402-424 | `text/event-stream` | `EventV1.to_dict()` JSON — `schema_version`, `job_id`, `stage`, `progress`, `severity`, `timestamp`, `message`, `payload`, `event_type` |
| `WS /ws/pipeline` | WebSocket | `app/main.py` | 427-465 | — | `EventV1.to_dict()` JSON (same schema as SSE) |
| `WS /stream/presence` | WebSocket | `app/pipeline/presence_server.py` | — | — | `presence.state` envelope with `{ cognitive, telemetry, vibe }` payload (NOT EventV1) |
| `WS *:8765` (character) | WebSocket | `app/pipeline/ws_server.py` | — | — | Compact camelCase JSON (NOT EventV1) |
| `GET /api/pipeline/{id}/stream` | SSE | `app/pipeline/pipeline_api.py` | — | `text/event-stream` | **Raw dict** (legacy, not EventV1) |

**Primary pipeline streaming endpoints** are the two in `app/main.py`. Both already emit fully typed EventV1.

### 2. Frontend Storage Buffers

| File | Variable | Type | Lines | Role |
|------|----------|------|-------|------|
| `core/store.ts` | `logEntries` | `LogEntry[]` | 69-198 | **Primary event buffer** — appended on every `log.line` event |
| `core/store.ts` | `stages` | `Record<string, StageData>` | 69-198 | **Stage state tracker** — mutated on `stage.started/completed/failed/skipped` |
| `core/store.ts` | `currentStage` | `string \| null` | 69-198 | Currently executing stage name |
| `core/store.ts` | `completedStages` | `string[]` | 69-198 | Ordered list of finished stages |
| `core/store.ts` | `progress` | `number` | 69-198 | 0-100 composite progress |
| `core/store.ts` | `phase` | `PipelinePhase` | 69-198 | `idle` \| `running` \| `completed` \| `failed` |
| `core/store.ts` | `errorMessage` | `string \| null` | 161-197 | Terminal error message |
| `core/store.ts` | `outputPath` | `string \| null` | 161-197 | Final output file path |
| `core/store.ts` | `guardianMood` | `GuardianMood` | 69-198 | Mood state derived from current event |
| `core/store.ts` | `guardianMessage` | `string` | 69-198 | Message derived from event |
| `hooks/usePipelineLogs.ts` | `logEntries` | `LogEntry[]` | 8 | **Read-only derived** — capped at 500, formatted as `terminalLines` |
| `core/use-presence.ts` | `_state` | `PresenceData` | 152-323 | Separate WebSocket state (not pipeline) |

### 3. Presentation Layer Boundaries

| Component | File | Consumes From | Renders | Annotations |
|-----------|------|--------------|---------|-------------|
| `LogViewer` | `components/pipeline/LogViewer.tsx` | `usePipelineLogs()` hook (reads store) | Timestamped log lines with colored stage tags, level-based coloring, auto-scroll | Stage tags hardcoded to 8 backend pipeline stages — **MISMATCH** with 11-stage constant in `constants.ts` |
| `PipelineVisualizer` | `components/pipeline/PipelineVisualizer.tsx` | Zustand store (direct) | Stage pipeline flowchart with connections | Uses `STAGES` from `constants.ts` (11 stages) |
| `StageNode` | `components/pipeline/StageNode.tsx` | Props from `PipelineVisualizer` | Animated stage card with status icon, pulsing border | framer-motion animations |
| `StageConnector` | `components/pipeline/StageConnector.tsx` | Props from `PipelineVisualizer` | Animated connector line | Flowing dot animation |
| `DashboardPanel` | `components/dashboard/DashboardPanel.tsx` | Zustand store (direct) | Progress bar, current stage data, timing history | Key-value output display, last-5 history |
| `GuardianSpeech` | `components/guardian/GuardianSpeech.tsx` | Zustand store (direct) | Guardian mood + message | Uses `guardianMood` and `guardianMessage` |

---

## C. Discovery Report & UI Integration Plan

### 1. Files and Streaming Hooks Scanned

**Backend streaming routes:**
- `/mnt/windows/workspace/projects/ytbot/app/main.py` (lines 340-465) — SSE endpoint, WebSocket endpoint, dict deserializer, QueueBus
- `/mnt/windows/workspace/projects/ytbot/app/pipeline/ws_server.py` — Character WebSocket server (port 8765)
- `/mnt/windows/workspace/projects/ytbot/app/pipeline/presence_server.py` — Presence WebSocket server (port 8766)
- `/mnt/windows/workspace/projects/ytbot/app/pipeline/pipeline_api.py` — Legacy SSE endpoint (raw dicts)
- `/mnt/windows/workspace/projects/ytbot/app/pipeline/domain_models.py` (lines 40-146) — EventV1, SceneContract, PipelineJob, converters
- `/mnt/windows/workspace/projects/ytbot/app/pipeline/event_bus.py` (lines 38-59) — PipelineEvent frozen dataclass

**Frontend streaming consumers:**
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/api/pipelineClient.ts` (104 lines) — SSE EventSource establishment, `streamEvents()` method
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/core/store.ts` (228 lines) — Zustand store, streaming event handler (lines 69-198)
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/core/types.ts` (74 lines) — PipelineEvent/LogEntry/StageData types, `severityToLevel()` mapper
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/core/events.ts` (65 lines) — Detailed stage event payloads (NOT wired in)
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/core/use-presence.ts` (323 lines) — Presence WebSocket connection (separate channel)
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/hooks/usePipelineLogs.ts` (39 lines) — Derived hook: store → formatted log display
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/components/pipeline/LogViewer.tsx` (104 lines) — Log terminal component
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/components/pipeline/PipelineVisualizer.tsx` (53 lines) — Stage pipeline diagram
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/components/pipeline/StageNode.tsx` (170 lines) — Animated stage card
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/components/pipeline/StageConnector.tsx` (50 lines) — Connector line
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/components/dashboard/DashboardPanel.tsx` (112 lines) — Dashboard panel
- `/mnt/windows/workspace/projects/ytbot/app/ui/src/lib/constants.ts` (68 lines) — STAGES array, API URLs

### 2. Frontend Expectations vs. EventV1 Reality

| Aspect | Frontend Expects (current) | EventV1 Backend Emits (actual) | Match? |
|--------|---------------------------|-------------------------------|--------|
| Wire format | `PipelineEvent` interface: `{ schema_version, job_id, stage, progress, severity, timestamp, message, payload, event_type }` | Same structure from `EventV1.to_dict()` | **✓ EXACT MATCH** |
| Log entry transformation | `log.line` events → `{ timestamp, message, level: severityToLevel(severity), stage }` | EventV1 provides all four fields | **✓ MATCH** |
| Stage events | Switch on `event.event_type`: `stage.started`, `stage.completed`, `stage.failed`, `stage.skipped` | Backend emits these exact values | **✓ MATCH** |
| Severity → level mapping | `severityToLevel('ERROR')` → `'error'`, `'WARN'` → `'warn'`, `'INFO'` → `'info'`, else `'debug'` | EventV1 has `severity: 'INFO'\|'WARN'\|'ERROR'\|'DEBUG'\|'FATAL'` | **✓ MATCH** |
| Timestamp format | Handles both numeric (unix epoch) and ISO string | EventV1 emits ISO string `YYYY-MM-DDTHH:MM:SS.ffffffZ` | **✓ MATCH** |
| SceneContract data | No awareness — `payload: Record<string, unknown>` passes through opaque | Backend has SceneContract but does NOT emit it in EventV1 payload yet | **✗ NOT WIRED** |
| Detailed stage payloads | `events.ts` defines `StageEventPayload` discriminated union but **not wired** to store | `event_payloads.py` has typed payloads on backend but **not wired** to QueueBus | **✗ NOT WIRED** (both sides prepared but disconnected) |
| Stage ID scheme | `constants.ts` STAGES arrays has 11 entries (`planner`, `research`, `script`, ...) | `LogViewer.tsx` stageColors has 8 entries (`brain`, `fetch_video`, ...) | **✗ MISMATCH** — frontend uses two different stage lists |
| Avatar events | `avatar.ts` defines `AvatarVisualStateEnvelope` / `AvatarSpeechEnvelope` — **not wired** | `avatar_orchestrator.py` produces `CharacterOutput` — no EventV1 bridge | **✗ NOT WIRED** |

### 3. System-Wide UI Confidence Level: **HIGH**

The primary SSE and WebSocket endpoints already emit fully typed EventV1, and the frontend store already correctly parses `event_type`, `severity`, `stage`, `message`, `timestamp`, `progress`, and `payload` from the wire. The `severityToLevel()` mapper and `LogEntry` type are aligned. No breaking format change is required for the existing log and stage lifecycle features.

### 4. Step 7 UI Integration Risk Score: **LOW**

The stream format change from raw dicts to EventV1 has already occurred on the primary endpoints (`app/main.py`), and the frontend types were updated to match in a prior migration step. The risk of introducing new structured metadata (SceneContract, avatar events, typed payloads) is LOW because the `payload: Record<string, unknown>` field on EventV1 acts as a backward-compatible extension point — unknown keys are silently passed through to the existing switch statement without breaking current rendering.

---

## D. Strictly Immutable UI Zone Declaration

The following boundaries are marked as **Strictly Immutable UI Zones** — the store is the exclusive writer; hooks and components are read-only consumers:

```
                      ┌─────────────────────────────┐
                      │   Zustand Store (store.ts)   │
                      │   SINGLE WRITER              │
                      │   streamEvents callback      │
                      │   is the ONLY code that      │
                      │   calls set() on pipeline    │
                      │   state                      │
                      └────────────┬────────────────┘
                                   │ read-only
                 ┌─────────────────┼─────────────────┐
                 ▼                 ▼                   ▼
        ┌──────────────┐  ┌──────────────┐  ┌──────────────┐
        │ usePipeline  │  │ Pipeline     │  │ Dashboard    │
        │ Logs() hook  │  │ Visualizer   │  │ Panel        │
        │ (derived)    │  │ (component)  │  │ (component)  │
        └──────────────┘  └──────────────┘  └──────────────┘
                 │
                 ▼
        ┌──────────────┐
        │ LogViewer    │
        │ (component)  │
        └──────────────┘
```

**Rule:** Components never call `set()` on the store directly. The `streamEvents()` callback in `store.ts:69-198` is the sole mutation pathway for pipeline event data. Hooks (`usePipelineLogs`) perform read-only derivation (truncation, formatting) and never write back.

---

## E. Architectural Notes for Future Wiring

1. **SceneContract injection:** The EventV1 `payload` field is the natural carrier for `SceneContract` metadata. Backend should emit `payload.scene_id`, `payload.scene_title`, `payload.duration_seconds`, `payload.shot_type` on relevant events. Frontend store already passes `payload: Record<string, unknown>` through — these keys will arrive without any schema change.

2. **Stage list reconciliation:** The `LogViewer.tsx` stage color map (8 backend subprocess stages) and `constants.ts` STAGES array (11 pipeline stages) describe different abstraction levels. Any new SceneContract-aware component should key off the backend stage names emitted in `event.stage`, not the static constants list.

3. **Typed payload bridge:** `core/events.ts` (frontend) and `app/pipeline/event_payloads.py` (backend) are both implemented but neither is wired. A future step should connect `QueueBus` to emit typed payloads and the store switch to parse `payload` through a discriminated union.

4. **Unified streaming channel:** Currently two independent channels (SSE for pipeline, WS for presence). A merged channel would eliminate the `use-presence.ts` separate WebSocket but is not required for the current migration phase.
