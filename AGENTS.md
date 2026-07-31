## Project Context: YTBot

YTBot is an autonomous YouTube video production pipeline. Backend is Python/FastAPI, frontend is React/TypeScript with Vite. The pipeline runs shell scripts as subprocesses orchestrated by the server.

---

### Architecture State (Jul 2026)

**Key files:**
- `app/main.py` — FastAPI server + subprocess orchestrator (port 8769)
- `app/pipeline/domain_models.py` — Typed event contracts for external broadcast
- `app/pipeline/event_bus.py` — EventBus, EventType enum, PipelineEvent envelope
- `app/pipeline/event_payloads.py` — Typed payload dataclasses (exist but not wired)
- `app/pipeline/executor.py` — Internal PipelineExecutor (3 typed publishers)
- `app/pipeline/pipeline.py` — Stage classes, PipelineContext state carrier
- `brain.py` — Cinematic director agent: LLM story breakdown → structured shot output; `run()` builds `PipelineJob` with `SceneContract` sequences via `_build_pipeline_job()` adapter; `_last_pipeline_job` module-level var for typed access
- `app/ui/src/core/types.ts` — Frontend types matching EventV1 schema
- `app/ui/src/core/store.ts` — Zustand store, SSE event handler
- `analysis/brain_output_migration_analysis.md` — brain.py output schema, consumer dependency map, key translation strategy
- `ARCHITECTURE_MIGRATION_PLAN.md` — Full typed-event migration plan

**Data flow:**
1. `POST /api/generate` spawns a `threading.Thread` running `_run_orchestrator`
2. Orchestrator iterates `PIPELINE_STEPS` (brain → fetch_video → find_scenes → cut_clips → select_clips → clean_srt → make_subs → build_reel)
3. Each step runs via `subprocess.Popen` with `sys.executable`
4. Every stdout line is pushed to a `queue.Queue` as `PipelineEvent.to_dict()` with `EventType.LOG_LINE`
5. Stage lifecycle emits `STAGE_STARTED`, `STAGE_COMPLETED`, `STAGE_FAILED`, `PIPELINE_COMPLETED`, `PIPELINE_FAILED`
6. SSE `/api/pipeline/{id}/stream` reads queue → reconstructs `PipelineEvent` → converts to `EventV1` via `event_v1_from_pipeline_event()` → serializes
7. WS `/ws/pipeline` does the same conversion
8. Frontend `EventSource` handler parses `EventV1` (fields: `event_type`, `severity`, `stage`, `message`, `timestamp`, `progress`, `payload`)

**Current migration phase:** Steps 1-5 and 7 of the 11-step plan are done. Raw inline dicts removed from `app/main.py`. All event emissions are typed `PipelineEvent` instances. External output uses `EventV1` with `schema_version: "1.0"`. `brain.py` builds a typed `PipelineJob` with `SceneContract` sequences via `_build_pipeline_job()` adapter; backward-compat `dict` output preserved.

**Typed contract location:** `app/pipeline/domain_models.py`
- `EventV1` — external event envelope with .to_dict()
- `SceneContract` — per-shot state with lifecycle helpers
- `PipelineJob` — run-level aggregate
- `Severity` enum derived from EventType
- `event_v1_from_pipeline_event()` / `pipeline_event_from_event_v1()` round-trip converters

**EventBus hierarchy** (all in `event_bus.py`):
- `EventBus` — base with subscribe/publish
- `LoggingEventBus` — logs to logger
- `FileEventBus` — persists to JSONL + replay
- `TelemetryEventBus` — metrics collection
- `CompositeEventBus` — fans out to multiple buses
- `QueueBus` (in `app/main.py`) — bridges PipelineEvent → queue dict

**What remains (migration plan steps 4-6, 8-11):**
- Step 4: Add `updated_at` to `PipelineContext`
- Step 5: Wire `SceneContract` into brain.py output
- Step 6: WS emits EventV1 (done, but listed in plan)
- Step 8: Frontend LogViewer reads SceneContract
- Step 9: Replace all QueueBus raw dicts with typed payloads (done for app/main.py)
- Step 10: Deprecate legacy subprocess path
