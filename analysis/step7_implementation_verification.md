# Step 7 — Frontend SceneContract & Stage Abstraction Migration: Verification Summary

## Changes Made

### 1. `app/ui/src/core/types.ts`
- Added `SceneContractData` interface: `sceneId`, `jobId`, `prompt`, `visualPrompt`, `voiceover`, `soundDesign`, `status` (`PENDING | GENERATING | COMPLETE | FAILED`), `startedAt`, `completedAt`, `outputPath`
- Extended `PipelineStore` with two new fields: `scenes: Record<string, SceneContractData>` and `currentSceneId: string | null`

### 2. `app/ui/src/lib/constants.ts`
- Removed no imports/exports, but added two helper functions:
  - `getStageColor(stageId: string): string` — looks up known stage ID in curated `STAGES` array; falls back to deterministic hash-based color from a 15-color palette
  - `getStageLabel(stageId: string): string` — looks up known stage ID in `STAGES` array; falls back to title-cased, underscore-replaced derivation from the raw stage ID string
- `STAGES` array is preserved as a **display metadata lookup** — no longer used for execution state tracking

### 3. `app/ui/src/core/store.ts`
- Removed `STAGES` import (was used for `createInitialStages()` and progress denominator)
- Removed `createInitialStages()` function entirely
- `stages` now starts as `{}` (lazy-initialized on first `stage.started` event)
- Two new state variables: `scenes: {}`, `currentSceneId: null`
- **StartPipeline** — clears `scenes` and `currentSceneId` on reset
- **Reset** — clears `scenes` and `currentSceneId`
- **SceneContract payload interceptor** (runs *before* the event-type switch in the stream callback):
  - If `payload.scene_id` is present → sets `currentSceneId`
  - If `payload.scene_id` AND `payload.status` are present → immutably unpacks into the `scenes` map, tracking status lifecycle (`PENDING` / `GENERATING` / `COMPLETE` / `FAILED`), preserving existing fields via spread fallback
- **Stage lazy creation** — `stage.started` handler creates a stage entry only if one doesn't already exist, instead of pre-populating from the static `STAGES` array
- **Dynamic progress** — `computeProgress()` uses `Object.keys(stages).length` as the dynamic denominator

### 4. `app/ui/src/components/pipeline/LogViewer.tsx`
- Removed hardcoded `stageColors` record (`brain`, `fetch_video`, `find_scenes`, etc.)
- Now imports `getStageColor` from constants and uses it for dynamic stage coloring

### 5. `app/ui/src/components/pipeline/PipelineVisualizer.tsx`
- Removed `STAGES` import
- Now iterates `Object.keys(stages)` (dynamic runtime stage names from the event stream) instead of the hardcoded static array
- Uses `getStageLabel(stageId)` for labels instead of `stage.label` from the static array
- Stage ordering is insertion order from the store (matches backend execution order since events arrive sequentially)

## Not Changed (Preserved)

- `StageNode.tsx` — Already handled unknown stage IDs with `|| Brain` fallback icon; no changes needed
- `StageConnector.tsx` — Pure function of status pairs; no changes needed
- `usePipelineLogs.ts` — Read-only derivation hook; unchanged
- `use-presence.ts` — Separate WebSocket boundary; unchanged
- `pipelineClient.ts` — SSE connection; unchanged
- `MAX_LOG_ENTRIES` capping at 500 lines
- Severity-based color scheme
- Guardian mood/message derivation

## Build Verification

TypeScript compilation and Vite production build both pass cleanly:
```
> tsc -b && vite build
✓ 2537 modules transformed.
✓ built in 7.04s
```

## Incoming JSON Payload → Reactive Variable Mapping

| Backend EventV1 Payload Field | Store Mutation | Trigger |
|---|---|---|
| `payload.scene_id` | `currentSceneId = payload.scene_id` | Any event carrying a scene_id |
| `payload.scene_id` + `payload.status` | `scenes[id] = { sceneId, jobId, prompt, visualPrompt, voiceover, soundDesign, status, startedAt, completedAt, outputPath }` | Any event with full SceneContract state |
| `event.stage` (on `stage.started`) | `stages[id] = { status: 'running', ... }` (lazy-created if absent) | `stage.started` event |
| `event.stage` (on `stage.completed`) | `stages[id].status = 'completed'`, `stages[id].duration = payload.duration_ms` | `stage.completed` event |
| `event.stage` (on `stage.failed`) | `stages[id].status = 'failed'`, `stages[id].error = event.message` | `stage.failed` event |
| `event.stage` (on `stage.skipped`) | `stages[id].status = 'skipped'` | `stage.skipped` event |
| `event.message` + `event.severity` + `event.timestamp` + `event.stage` (on `log.line`) | `logEntries.push({ timestamp, message, level, stage })` | `log.line` event |
| Pipeline completion | `phase = 'completed'`, `progress = 100`, `outputPath/Url` from `/status` API | SSE stream close + `GET /status` |
| Pipeline failure | `phase = 'failed'`, `errorMessage` from `/status` API | SSE stream close + `GET /status` |
