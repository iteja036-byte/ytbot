# YTBot — Architecture Review & Migration Plan

## Role: Principal Software Architect

Review the currently available repository structure and any code provided in
this session. If information is missing, explicitly identify the unknowns
instead of making assumptions. Your goal is to produce a comprehensive,
risk-mitigated Migration & Integration Plan to transition the system to a
strongly typed, versioned, event-driven architecture using an evolutionary
adapter pattern.

Do NOT write or generate any implementation code. Focus purely on systemic
strategy, boundaries, and data design rules.

**Architecture Rules (non-negotiable):**

- No component may depend on a concrete provider implementation.
- Every pipeline stage communicates only through typed contracts.
- The EventBus is the only source of runtime state updates.
- UI components never infer backend state from text messages.
- Business logic must remain independent of FastAPI, React, or WebSocket
  implementations.

---

## 1. Data Contract Blueprint

### 1A. Current State — What Exists Versus What Is Wired

| Artifact | Location | Exists? | Actually Wired? |
|---|---|---|---|
| `PipelineEvent` envelope | `event_bus.py:38` | Yes | Yes |
| `EventType` (18 members) | `event_bus.py:16` | Yes | Yes |
| Typed payload dataclasses | `event_payloads.py:30–120` | **Yes** | **No** |
| `PipelineContext` (state carrier) | `pipeline.py:179` | Yes | Yes |
| `StageStatus` enum | `pipeline.py:62` | Yes | Yes |
| `ExecutionReport` | `executor.py:60` | Yes | Yes |
| Stage result types (7 contracts) | `types.py` | Yes | Yes |

**Critical Gap:** The `metadata: Mapping[str, Any]` field on `PipelineEvent`
is a loose bucket. Typed payloads (frozen dataclasses with `__post_init__`
validation) exist in `event_payloads.py` but are never attached to the event.
The active subprocess path in `app/main.py` bypasses both entirely, pushing
raw dicts to `queue.Queue`.

### 1B. Required: Versioned Event Schema (`domain_models.py`)

A new `domain_models.py` module must wrap the existing `PipelineEvent` with
versioning. The existing `PipelineEvent` stays as the **internal** envelope;
the new types cross the HTTP/WS boundary.

**EventV1** — replaces bare `PipelineEvent` in the external broadcast path:

| Field | Type | Source |
|---|---|---|
| `schema_version` | `Literal["1.0"]` | Hard-coded |
| `job_id` | `str` (UUID) | `execution_id` from current context |
| `stage` | `str \| None` | `event.stage` |
| `progress` | `float` (0–100) | Computed from stage count or supplied |
| `severity` | `Enum("DEBUG","INFO","WARN","ERROR","FATAL")` | Derived from `EventType` |
| `timestamp` | `str` (ISO-8601) | `event.occurred_at` |
| `message` | `str` | `event.message` |
| `payload` | `dict[str,Any]` | Serialised typed payload |
| `event_type` | `str` | `event.event_type.value` |

**SceneContract** — per-shot generation status:

| Field | Type | Constraints |
|---|---|---|
| `scene_id` | `str` | UUID |
| `job_id` | `str` | FK to PipelineJob |
| `prompt` | `str` | The user's original prompt |
| `visual_prompt` | `str` | Generated T2V prompt |
| `voiceover` | `str` | Narration |
| `sound_design` | `str` | Sound FX description |
| `status` | `SceneStatus` enum | `PENDING` → `GENERATING` → `COMPLETE \| FAILED` |
| `started_at` | `str \| None` | ISO-8601 |
| `completed_at` | `str \| None` | ISO-8601 |
| `output_path` | `str \| None` | Rendered video path |

**PipelineJob** — run-level aggregate:

| Field | Type |
|---|---|
| `job_id` | `str` |
| `prompt` | `str` |
| `current_stage` | `str \| None` |
| `status` | `StageStatus` |
| `created_at` | `str` (ISO-8601) |
| `updated_at` | `str` (ISO-8601) |
| `scenes` | `list[SceneContract]` |

### 1C. Implementation Rule

`domain_models.py` must import from `event_bus.py` and `types.py` — never the
reverse. It sits one layer above the pipeline internals.

---

## 2. Zero-Risk Dependency & Execution Order

Build infrastructure outward from the core contract definitions. Never touch
business logic until the infrastructure around it is proven.

### Step 1: `domain_models.py` + EventV1 adapter

- Create `app/pipeline/domain_models.py` with `EventV1`, `SceneContract`,
  `PipelineJob`, `SceneStatus`
- Write `event_to_v1(event: PipelineEvent) -> EventV1` converter
- Write `v1_to_event(v1: EventV1) -> PipelineEvent` reverse converter
- **Test:** Unit test round-trip (assert no data loss)

### Step 2: Wire typed payloads into `EventBus`

- Modify `QueueBus` (in `app/main.py`) to accept `event_from_payload()`
  instead of raw dicts
- Replace inline dict construction in `_run_orchestrator()` with typed payload
  calls
- **Test:** Assert `QueueBus.publish()` produces `PipelineEvent` with valid
  typed `metadata._payload_type`

### Step 3: Convert SSE endpoint to emit `EventV1`

- `stream_events()` currently yields raw dicts via
  `json.dumps(event, default=str)`
- Insert `event_to_v1()` before serialization
- **Test:** Subscribe to SSE, validate every event against the `EventV1` JSON
  schema

### Step 4: Add `created_at` / `updated_at` to `PipelineContext`

- `PipelineContext` already has `started_at` but no `updated_at`
- Add `updated_at: str = ""` — set on every `with_stage_*` mutation
- **Test:** Assert `updated_at` changes after `with_stage_completed()`

### Step 5: Wire `SceneContract` into `brain.py` output

- `brain.py` already outputs JSON with a `shots` array
- Replace raw dict serialization with `SceneContract` serialization
- Add `scene_id` (UUID) to each shot
- **Test:** `python brain.py "prompt"` produces `brain_output.json` with all
  `SceneContract` fields

### Step 6: FastAPI WebSocket emits `EventV1`

- `/ws/pipeline` currently sends raw dicts
- Apply `event_to_v1()` before `websocket.send_json()`
- **Test:** WS client receives valid `EventV1` throughout pipeline lifecycle

### Step 7: Frontend `PipelineClient` parses `EventV1`

- Update `PipelineEvent` TypeScript interface to match `EventV1`
- Add `schema_version` validation — discard events with unknown version
- **Test:** UI shows correct stage transitions

### Step 8: Frontend `LogViewer` reads `SceneContract`

- Connect `SceneContract.scene_id` → UI progress tracking
- **Test:** Each scene shows status (PENDING → GENERATING → COMPLETE)

### Step 9: Replace `QueueBus` raw dicts with typed payloads

- Remove all inline `event_queue.put({...})` calls in `app/main.py`
- Use `event_from_payload()` factory exclusively
- **Test:** All SSE events have valid `_payload_type` in metadata

### Step 10: Deprecate legacy subprocess path

- No code change — just add a deprecation comment.
- Final step after all typed infrastructure is proven at integration-test
  level.

**At every step:** The previous step's tests must pass. No step modifies
`brain.py`'s core LLM logic.

---

## 3. Business Logic Preservation Guardrails

### Strategy: Interface Injection, Not Rewriting

`brain.py` has three layers:

```
[CLI: main() / sys.argv]
    → [run(prompt)]
        → [_generate_via_llm()]  →  [AIClient.generate_json()]
        → [_generate_template()] →  [hardcoded TEMPLATE_SHOTS]
```

The **only** interface change required is at the `run()` return boundary:

**Current (raw dict):**
```python
return {"title": ..., "shots": [...each shot is a dict...]}
```

**Target (typed):**
```python
from app.pipeline.domain_models import SceneContract, SceneStatus

return PipelineJob(
    job_id=execution_id,
    prompt=prompt,
    scenes=[
        SceneContract(scene_id=uuid_str, ..., status=SceneStatus.COMPLETE),
    ],
    ...
)
```

**Guardrails enforced:**

1. The LLM system prompt `SYSTEM_PROMPT` stays **identical** — it is the
   reasoning behavior, not the I/O format.
2. `_generate_via_llm()` still calls
   `client.generate_json(GenerationRequest(...))` — no change.
3. `_generate_template()` still returns hardcoded data — only the wrapping
   serialization changes.
4. `main()` still writes `brain_output.json` — the file is still produced.
5. Consumers that read `brain_output.json` (`upload.py`, `memory.py`) see no
   schema change at this stage. The `SceneContract` wrapping only applies to
   the in-memory return value.

**Rollback:** If the typed return breaks anything, revert `run()` to return
`dict` — zero business logic is touched.

---

## 4. Risk Management & Failure Boundaries

### 4A. Breaking Changes — Connection Packet Drops

| Risk | Likelihood | Mitigation |
|---|---|---|
| SSE event parsing fails on frontend due to new `EventV1` schema | Medium | Add `schema_version` field; frontend ignores unknown versions |
| `QueueBus` typed payloads add fields that stringify differently in JSON | Low | `json.dumps(event.to_dict(), default=str)` already handles all types |
| WebSocket binary framing differs from SSE text framing | Low | WS uses `send_json()` — application-level serialization, no framing change |
| Typed payload validation (`__post_init__`) rejects previously-passing data | Medium | Validate against existing `event_payloads.py` test suite before deployment |

### 4B. Compatibility — Async/Sync State Synchronization

The system has two timelines:

```
FastAPI async event loop  ←→  threading.Thread (sync)  ←→  queue.Queue
```

| Risk | Current State | Fix |
|---|---|---|
| Thread writes to `_runs[exec_id]` while FastAPI reads it | Protected by GIL on dict ops, but no explicit lock | Add `threading.Lock` around `_runs` mutations |
| SSE stream outlives thread | Heartbeat every 2s; thread death detected via `run["status"]` | Already mitigated |
| WS client disconnects mid-stream | `WebSocketDisconnect` caught; thread keeps running | Acceptable — daemon thread terminates with server |
| Typed payload in metadata grows SSE payload size | `metadata` added to every `PipelineEvent` | Acceptable (sub-1KB). Monitor if latencies exceed 200ms per event |

### 4C. Rollback Criteria

Abort the migration and revert to raw dicts if **any** of these triggers:

1. The frontend shows `"schema_version not supported"` for more than 1% of
   SSE events.
2. Any `__post_init__` in typed payloads raises `ValueError` in production
   (not caught by `try/except`).
3. Round-trip test
   `payload_from_event(event_from_payload(p)) == p` fails for any payload
   class.
4. SSE event latency exceeds 500ms on the `/api/pipeline/{id}/stream`
   endpoint (measured from publish to frontend receipt).
5. `brain.py` `run()` raises an exception that was previously silently
   caught — **stop immediately**, the typed return wrapper has a bug.

**Revert:** `git checkout HEAD~10 app/pipeline/domain_models.py app/main.py`
and toggle the format flag.

### 4D. Testing Strategy

| Step | Test | Method |
|---|---|---|
| 1 | EventV1 round-trip | `python -c "from app.pipeline.domain_models import *; ... assert roundtrip"` |
| 2 | Typed payload serialization | Pytest: assert `event.metadata["_payload_type"] == "StageStartedPayload"` |
| 3 | SSE EventV1 format | `curl -N /api/pipeline/{id}/stream` → validate every `data:` line against JSON Schema |
| 4 | PipelineContext.updated_at | Assert `c.updated_at != c.started_at` after `with_stage_completed()` |
| 5 | brain.py SceneContract | `python brain.py "test"` → `json.loads("brain_output.json")["scenes"][0]["scene_id"]` exists |
| 6 | WS EventV1 | WebSocket test client → validate first message has `schema_version == "1.0"` |
| 7–8 | Frontend rendering | Manual: watch UI for correct phase transitions during a real pipeline run |

---

## 5. Future Extension Boundaries

Each provider interface must define three contracts: **input**, **output**,
**error**. These belong in a new `app/providers/contracts.py` module. The
existing `ProviderInterface` in `app/providers/interfaces.py` is LLM-only
(text generation, embeddings). A parallel set is needed for media providers.

### 5A. Video Provider

```python
class VideoProvider(Protocol):
    async def generate(
        self,
        prompt: str,                   # visual_prompt from SceneContract
        *,
        duration_seconds: int,
        resolution: tuple[int, int] = (1080, 1920),
        fps: int = 30,
    ) -> VideoResult:
        ...
    async def health(self) -> ProviderHealth: ...
```

- **Input:** `prompt: str`, `duration_seconds`, optional `resolution`/`fps`
- **Output:** `VideoResult(output_path, format, duration_seconds, file_size_bytes)`
- **Error:** `VideoGenerationError`, `ResolutionNotSupportedError`, `DurationExceededError`

### 5B. Audio Provider

```python
class AudioProvider(Protocol):
    async def synthesize(
        self,
        text: str,                     # voiceover from SceneContract
        *,
        voice: str = "default",
        speed: float = 1.0,
        format: str = "mp3",
    ) -> AudioResult:
        ...
```

- **Input:** `text: str`, optional `voice`, `speed`, `format`
- **Output:** `AudioResult(output_path, format, duration_seconds)`
- **Error:** `SynthesisError`, `VoiceNotFoundError`, `TextTooLongError`

### 5C. Music Provider

```python
class MusicProvider(Protocol):
    async def compose(
        self,
        mood: str,                     # from SceneContract or PipelineJob
        *,
        duration_seconds: int,
        genre: str | None = None,
        bpm: int | None = None,
    ) -> AudioResult:
        ...
```

- **Input:** `mood: str`, `duration_seconds`, optional `genre`, `bpm`
- **Output:** `AudioResult` (shared with AudioProvider)
- **Error:** `CompositionError`, `MoodNotSupportedError`

### 5D. Subtitle Provider

```python
class SubtitleProvider(Protocol):
    async def generate(
        self,
        transcript: str,
        *,
        format: str = "srt",
        max_line_length: int = 42,
        language: str = "en",
    ) -> SubtitleResult:
        ...
```

- **Input:** `transcript: str`, optional `format`, `max_line_length`, `language`
- **Output:** `SubtitleResult(content, format, language, line_count, word_count)`
- **Error:** `SubtitleGenerationError`, `UnsupportedFormatError`

### 5E. Storage Provider

```python
class StorageProvider(Protocol):
    async def upload(self, local_path: str, *, remote_key: str | None = None,
                     content_type: str | None = None) -> StorageResult: ...
    async def download(self, remote_key: str, local_path: str) -> Path: ...
    async def delete(self, remote_key: str) -> None: ...
    async def list(self, prefix: str) -> list[StorageItem]: ...
```

- **Input:** Varies by method — `local_path`, `remote_key`, `content_type`
- **Output:** `StorageResult(url, remote_key, size_bytes)`, `StorageItem(key, size, modified_at)`
- **Error:** `StorageConnectionError`, `StorageAuthError`, `FileNotFoundError`, `QuotaExceededError`

### 5F. Authentication Provider

```python
class AuthProvider(Protocol):
    async def authorize(self, platform: str) -> AuthToken: ...
    async def refresh(self, token: AuthToken) -> AuthToken: ...
    async def revoke(self, token: AuthToken) -> None: ...
    async def validate(self, token: AuthToken) -> bool: ...
```

- **Input:** `platform: str` (e.g., "youtube", "tiktok")
- **Output:** `AuthToken(token, refresh_token, expires_at, scopes)`
- **Error:** `AuthFailedError`, `TokenExpiredError`, `PlatformNotSupportedError`

### Extension Point Stability Rule

Every provider `Protocol` must live in `app/providers/contracts.py` and import
zero implementation files. A new provider (e.g., `RunwayMLVideoProvider`)
implements the Protocol and registers itself in a factory — the calling code
never imports the concrete class. The `ProviderFactory` in
`app/providers/factory.py` already follows this pattern for LLM providers; it
must be replicated for these six provider types.

---

## Master Execution Checklist

```
☐ 1. Create app/pipeline/domain_models.py
     1a. Define EventV1 (schema_version, job_id, stage, progress, severity,
         timestamp, message, payload)
     1b. Define SceneStatus enum (PENDING, GENERATING, COMPLETE, FAILED)
     1c. Define SceneContract (scene_id, job_id, prompt, visual_prompt,
         voiceover, sound_design, status, timestamps, output_path)
     1d. Define PipelineJob (job_id, prompt, current_stage, status,
         created_at, updated_at, scenes)
     1e. Write event_to_v1() converter
     1f. Write v1_to_event() reverse converter
     ✓ TEST: Round-trip assert event_to_v1(v1_to_event(e)) == e

☐ 2. Wire typed payload factories into EventBus path
     2a. Modify QueueBus.publish() to call event_from_payload()
     2b. Replace all inline event_queue.put({...}) dict constructions in
         app/main.py with typed payloads
     ✓ TEST: Every SSE event has _payload_type in metadata

☐ 3. Convert SSE endpoint to EventV1
     3a. Insert event_to_v1() before json.dumps() in stream_events()
     3b. Add schema_version to every SSE event
     ✓ TEST: curl /stream → every data: line is valid EventV1 JSON

☐ 4. Add updated_at to PipelineContext
     4a. Add updated_at field, set in with_stage_* methods
     4b. Bump PipelineJob.updated_at on each stage transition
     ✓ TEST: updated_at > started_at after stage completion

☐ 5. Wire SceneContract into brain.py output
     5a. Import SceneContract, SceneStatus into brain.py
     5b. Wrap return value of run() as PipelineJob
     5c. Generate scene_id UUID for each shot
     5d. Preserve brain_output.json file format for legacy consumers
     ✓ TEST: brain.py output has valid scene_id and status fields
     ✓ TEST: upload.py still reads brain_output.json unchanged

☐ 6. Convert WebSocket endpoint to EventV1
     6a. Apply event_to_v1() before websocket.send_json()
     ✓ TEST: WS client receives schema_version on first message

☐ 7. Update frontend PipelineEvent interface
     7a. Mirror EventV1 fields in pipelineClient.ts
     7b. Add schema_version validation on receipt
     7c. Ignore events with unrecognized version
     ✓ TEST: UI stage transitions match backend

☐ 8. Frontend LogViewer reads SceneContract
     8a. Connect scene_id to progress tracking
     8b. Render scene status tags
     ✓ TEST: Each shot shows PENDING→GENERATING→COMPLETE flow

☐ 9. Deprecation marker on raw-dict subprocess path
     9a. Add logging.warning("DEPRECATED: raw dict path") to QueueBus
     ✓ TEST: No behavior change — log only

☐ 10. Create app/providers/contracts.py with six provider Protocols
     10a. VideoProvider
     10b. AudioProvider (shared AudioResult with MusicProvider)
     10c. MusicProvider
     10d. SubtitleProvider
     10e. StorageProvider
     10f. AuthProvider
     ✓ TEST: Each Protocol is importable and type-checks without importing
        any implementation

☐ 11. Final integration test
     11a. Start server, start pipeline, observe SSE stream
     11b. All events have schema_version == "1.0"
     11c. brain.py output contains valid SceneContract array
     11d. Frontend shows correct log entries + scene progression
     11e. Rollback smoke test: revert to HEAD~10 → everything still works
```
