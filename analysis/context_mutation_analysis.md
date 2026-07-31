# PipelineContext Mutation & Concurrency Analysis

## A. Context Mutation & Data Flow Graph

```
[PipelineExecutor.execute()]
    │
    ├── PipelineContext.bootstrap(prompt, config)
    │     └── new PipelineContext(execution_id, workspace_dir, started_at, original_prompt)
    │
    └── Pipeline.run(prompt)
          │
          ├── [for each stage]:
          │     │
          │     ├── context.with_stage_started(name)
          │     │     └── replace() → new ctx (current_stage=name, stage_status[name]=RUNNING)
          │     │
          │     ├── stage.execute(context)
          │     │     └── replace() → new ctx (plan=..., research=..., script=..., etc.)
          │     │
          │     ├── Pipeline._invoke_stage()
          │     │     └── new_ctx.with_stage_completed(name, duration_ms=N)
          │     │           └── replace() → new ctx (current_stage=None,
          │     │                completed_stages+=[name], stage_durations_ms[name]=N,
          │     │                last_completed_at=now(), stage_status[name]=COMPLETED)
          │     │
          │     └── [if skip]: _record_skipped() / _record_prestaged()
          │           └── with_stage_skipped() / with_stage_completed()+with_warning()
          │                 └── replace() → new ctx
          │
          └── return final context
                │
                └── [PipelineExecutor] CheckpointStore.save(exec_id, context)
                      └── json.dumps(context.to_dict()) → .checkpoints/{exec_id}.json
                            │
                            └── [on resume] _context_from_dict(data)
                                  └── PipelineContext(execution_id=..., ...)   (raw constructor)
```

**Thread boundary** (`StageRunner._execute_with_timeout`):
```
[Calling thread]  ──spawns──►  [_run_in_thread: stage.execute(ctx)]
       │                              │
       │  thread.join(timeout=300)    │  writes result into list[PipelineContext|Exception]
       │  ←─────── returns ──────────│
       │
       └── with_stage_completed() called synchronously after join
```

---

## B. Mutation Target Categorization

### 1. Confirmed Mutation Points
Every mutation goes through `dataclasses.replace()` returning a **new instance**. No in-place attribute writes exist.

| Location | Method | Pattern |
|---|---|---|
| `pipeline.py:234` | `PipelineContext.with_stage_started()` | `replace(self, current_stage=stage, stage_status={...self.stage_status..., stage: RUNNING})` |
| `pipeline.py:239` | `PipelineContext.with_stage_completed()` | `replace(self, current_stage=None, completed_stages=[...], stage_durations_ms={...}, stage_status={...}, last_completed_at=..., **updates)` |
| `pipeline.py:261` | `PipelineContext.with_stage_skipped()` | `replace(self, current_stage=None, stage_status={...}, warnings=[...])` |
| `pipeline.py:270` | `PipelineContext.with_stage_failed()` | `replace(self, current_stage=None, stage_status={...}, errors=[...])` |
| `pipeline.py:279` | `PipelineContext.with_warning()` | `replace(self, warnings=[...])` |
| `pipeline.py:217` | `PipelineContext.bootstrap()` | `cls(execution_id=..., workspace_dir=..., started_at=..., original_prompt=...)` — classmethod constructor |
| `pipeline.py:1124` | `Pipeline._invoke_stage()` | `stage.execute(context)` → `new_ctx.with_stage_completed(name, duration_ms=elapsed_ms)` |
| `pipeline.py:1151` | `Pipeline._record_prestaged()` | `context.with_stage_completed(...).with_warning(...)` — chains two `replace()` calls |
| `pipeline.py:1167` | `Pipeline._record_skipped()` | `context.with_stage_skipped(...)` |
| `executor.py:108` | `CheckpointStore.save()` | `json.dumps(context.to_dict())` — serializes snapshot |
| `executor.py:142` | `_context_from_dict()` | `PipelineContext(execution_id=data["execution_id"], ...)` — raw constructor, NOT `bootstrap()` |
| `executor.py:200` | `StageRunner.run()` | Publishes events but does not mutate context; hands context through to stage |

### 2. Potential Mutation Points
| Location | Mechanism | Risk |
|---|---|---|
| `executor.py:142` `_context_from_dict()` | Reconstructs using raw `PipelineContext(...)` constructor (bypasses `bootstrap`). If a field is added to PipelineContext but NOT added here, the reconstructed context silently drops it. | **High** — `updated_at` would be lost on checkpoint resume if not in `to_dict()` output AND not in `_context_from_dict()` |
| `pipeline.py:282` `to_dict()` | Manual dict serialization. Any new field not listed here is invisible to checkpoint/SSE. | **Medium** — must add `updated_at` to the dict |
| `executor.py:116` `CheckpointStore.save()` → `os.replace(tmp, path)` | Atomic file swap. No risk of partial write, but two executor threads saving different `execution_id` files race on `Path.iterdir()` in `list_checkpoints()`. | **Low** — separate files per execution, no PipelineContext corruption |
| `executor.py:276` `_run_in_thread()` | Spawns daemon thread that writes `result_holder[0] = stage.execute(context)`. The stage receives a reference to the current context but operates on a **copy** (every `execute()` calls `replace()` internally). The thread reads `context` fields but never mutates the original. | **Low** — immutable pattern protects against concurrent mutation |

### 3. Unreachable During Analysis
| Location | Boundary | Reason |
|---|---|---|
| `app/main.py` subprocess scripts | Process-level isolation | `subprocess.Popen` runs `brain.py`, `fetch_video.py`, etc. in child processes. They never import or reference `PipelineContext`. Communication is via JSON files (`lines.json`, `brain_output.json`). |
| `app/pipeline/event_payloads.py` | Not wired | Typed payload dataclasses exist but are never hooked into the event bus. No effect on context. |
| `brain.py` | No PipelineContext import | Runs as standalone CLI or subprocess. Returns `dict` with `shots[]`. No awareness of `PipelineContext`. |
| All provider adapters (`app/providers/adapters.py`) | Injected callables | Operate on primitive types (strings, paths), never on `PipelineContext`. |

---

## C. Discovery Report & Architectural Recommendation

### 1. Files and functions scanned

| File | Functions Scanned |
|---|---|
| `app/pipeline/pipeline.py` | `PipelineContext` (class + 6 methods + `to_dict()`), `Pipeline.run()`, `Pipeline._invoke_stage()`, `Pipeline._record_prestaged()`, `Pipeline._record_skipped()`, `Pipeline._fire_checkpoint()`, all 10 stage classes' `execute()` methods (PlannerStage, ResearchStage, ScriptStage, AssetCollectionStage, VoiceoverStage, VideoGenerationStage, SubtitleStage, ThumbnailStage, MetadataStage, UploadStage, NotificationStage), `build_default_stages()` |
| `app/pipeline/executor.py` | `PipelineExecutor.execute()`, `PipelineExecutor._get_or_create_exec_id()`, `StageRunner.run()`, `StageRunner._execute_with_timeout()`, `StageRunner._run_in_thread()`, `StageRunner._sleep_before_retry()`, `StageRunner._publish()`, `CheckpointStore.save()`, `CheckpointStore.load()`, `CheckpointStore.delete()`, `_context_from_dict()` |

### 2. Existing fields on PipelineContext
**22 fields total** — lines 178–214 of `pipeline.py`:

| Category | Fields |
|---|---|
| Identity/Config | `execution_id: str`, `workspace_dir: Path`, `started_at: str`, `original_prompt: str` |
| Core Artifacts | `plan: ProductionPlan \| None`, `research: ResearchResult \| None`, `script: ScriptResult \| None`, `asset_manifest: AssetManifest \| None`, `video_manifest: VideoManifest \| None`, `subtitles: SubtitleResult \| None`, `thumbnail: ThumbnailResult \| None`, `output_metadata: MetadataResult \| None`, `upload: UploadResult \| None`, `notification: NotificationResult \| None` |
| Legacy | `asset_package: Any`, `final_video: Any`, `upload_result: Any`, `downloaded_assets: list[Any]`, `selected_clips: list[Any]`, `metadata: dict[str, Any]` |
| Provenance | `current_stage: str \| None`, `completed_stages: list[str]`, `stage_durations_ms: dict[str, int]`, `last_completed_at: str \| None`, `stage_status: dict[str, StageStatus]` |
| Diagnostics | `errors: list[str]`, `warnings: list[str]` |

**No `updated_at` field exists.**

### 3. Mutating/Cloning methods currently lacking `updated_at` modifications

All five `with_*` methods use `dataclasses.replace()` and set zero or more provenance fields. Every single one is missing an `updated_at` write:

| Method | Fields It Sets | Missing `updated_at`? |
|---|---|---|
| `with_stage_started` | `current_stage`, `stage_status` | **Yes** |
| `with_stage_completed` | `current_stage`, `completed_stages`, `stage_durations_ms`, `stage_status`, `last_completed_at` | **Yes** |
| `with_stage_skipped` | `current_stage`, `stage_status`, `warnings` | **Yes** |
| `with_stage_failed` | `current_stage`, `stage_status`, `errors` | **Yes** |
| `with_warning` | `warnings` | **Yes** |

Additionally, `_context_from_dict()` (executor.py:142) and `to_dict()` (pipeline.py:282) would need `updated_at` added to maintain round-trip fidelity through checkpoint save/load.

### 4. System-wide Confidence Level: **HIGH**

The mutation model is explicit, localised, and internally consistent. All state transitions are `dataclasses.replace()` calls — there is zero metaprogramming, no `__setattr__` abuse, no `copy()` or `deepcopy()` usage. The only reconstruction path (`_context_from_dict()`) is trivially auditable. All 10 stage `execute()` methods follow the same `replace()` idiom. No C extensions or runtime code generation touch PipelineContext.

### 5. Concurrency Risk & Step 4 Migration Risk Score: **MEDIUM**

The core structural risk is that `StageRunner._execute_with_timeout()` spawns a daemon thread that writes to a shared `result_holder` list while the calling thread joins and then applies `with_stage_completed()` synchronously — these two operations are serialized by the join, but the stage's own `execute()` method runs inside the daemon thread and may read stale fields from the context if it were mutated concurrently, though the immutable-replace pattern eliminates that risk since no concurrent writer exists for any given context instance; the checkpoint store's `save()` call writes to a file named by `execution_id`, so concurrent executors for different runs do not collide. Two concurrent `execute()` calls for the *same* `execution_id` would race on the checkpoint file, but that requires the caller to violate the single-thread-per-pipeline contract.

### 6. Design Recommendation: **Option A — `updated_at` owned directly on PipelineContext**

PipelineContext is already the single authority for execution state. Every mutation path already flows through `with_*` methods that call `replace()`. Adding `updated_at: str = ""` to the class and stamping `updated_at=_utc_now_iso()` in every `with_*` method requires zero structural changes to the clone pattern, the checkpoint serialization path, or any stage implementation.

**Why not Option B (PipelineJob peripheral):**

1. **Checkpoint serialization would diverge.** `to_dict()` already captures every field; `updated_at` would be automatically included. A peripheral `PipelineJob` would need its own serialization cycle, creating two timestamps that can drift apart if one branch of code forgets to update the aggregate but updates the context (or vice versa).

2. **Pause/resume requires a single timestamp authority.** On resume, `_context_from_dict()` reconstructs context from JSON. If `updated_at` lives on PipelineContext, it is instantly available with zero coordination. If it lives on a separate aggregate, the resume logic must reconstruct that aggregate from context metadata — an extra indirection with no benefit.

3. **Future features (stage-level progress histograms, retention policies, timeout detection) all need to query "when was the last state change?"** This is a property of the execution state itself, not of an inventory record. Putting it on the aggregate forces every consumer to join context ↔ aggregate data before answering a simple temporal query.

4. **Minimal blast radius.** Adding `updated_at: str = ""` to PipelineContext and stamping it in each `with_*` method is a 1-line field declaration + 1-line addition per method. The peripheral aggregate approach requires a new dataclass, a new import dependency, wiring through `PipelineExecutor.execute()`, and branching in `_context_from_dict()` to reconstruct it. The context-local approach is strictly less code and strictly fewer failure modes.
