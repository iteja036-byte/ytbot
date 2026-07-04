# Architecture — AI Video Creation Platform

> **Status**: Living document. This file is the *constitution* of the project.
> Every new agent, stage, or tool MUST be designed against it. If a future
> decision contradicts something written here, update this document **first**,
> then ship the change.

---

## 1. Purpose

A production-grade, provider-agnostic, distributed-capable platform that turns
a natural-language prompt into a publish-ready video. The system is built as
a sequence of **independent, swappable, dependency-injected agents** that
exchange **strongly-typed dataclass packages** over a **single shared
pipeline context**.

---

## 2. Agent inventory and ownership

| Agent             | Input                                | Output                      | Owns                                 |
|-------------------|--------------------------------------|-----------------------------|--------------------------------------|
| **Planner**       | raw prompt                           | `ProductionPlan`            | topic, structure, KPIs, style        |
| **Research**      | `ProductionPlan`                     | `KnowledgePackage`          | facts, citations, glossary, ideas    |
| **Script**        | plan + `KnowledgePackage`            | `ScriptPackage`             | screenplay, VO, captions, music cues |
| **Asset**         | plan + `KnowledgePackage` + script   | `AssetPackage`              | media, license, ranking, downloads   |
| **Editor**        | script + `AssetPackage`              | edited timeline + video     | cuts, captions, effects, render      |
| **Reviewer**      | rendered video + script              | review report               | quality, compliance, fixes           |
| **Publisher**     | video + metadata + review            | publish result              | upload, scheduling                   |

Hard rules:
* An agent **never** calls another agent's `produce()` / `execute()` method
  directly. It only consumes the package that the previous agent wrote into
  the shared `PipelineContext`.
* An agent **never** reaches into another module's private helpers or
  mutable state.
* An agent **never** performs I/O that another agent already owns (no
  downloader reaching for AI, no asset agent editing video, etc.).

---

## 3. The pipeline context

`app.pipeline.pipeline.PipelineContext` is the **only** state object shared
between agents. Every agent reads its declared inputs from the context,
produces its declared output, and writes the output back via a new
`PipelineContext` returned by `execute()`. Stages are **append-only** with
respect to context — they never mutate in place.

Artifacts tracked on the context (current contract):

```
execution_id, workspace_dir, started_at, original_prompt,
plan, research, script, asset_package,          # <-- new in this iteration
downloaded_assets, selected_clips, subtitles, final_video, metadata,
upload_result,
current_stage, completed_stages, stage_durations_ms,
stage_status, errors, warnings.
```

When a new artifact is added (e.g. `asset_package`), it MUST be:

1. Declared in `PipelineContext` with a `| None = None` default.
2. Threaded through `with_stage_completed(...)` on the producing stage.
3. Surfaced in `to_dict()`.
4. Documented in this file (section 2 and 6).

---

## 4. Package contracts (the "wire format" between agents)

All inter-agent payloads are **dataclass trees** living in their agent's
module. Every public package:

* is `@dataclass(slots=True)`,
* ships a `to_dict()` / `from_dict()` pair for JSON serialization,
* is **frozen-by-default** at the leaf level (candidates, citations, etc.),
* carries a `schema_version` and a `created_at` ISO-8601 timestamp,
* never contains open file handles, sockets, or non-serializable objects,
* never reaches into another agent's package types.

**Packages today**

* `ProductionPlan`     — `app.agents.planner`
* `KnowledgePackage`   — `app.agents.research`
* `ScriptPackage`      — `app.script.script_agent`
* `AssetPackage`       — `app.agents.asset_agent`   (new — see §6)

**Package invariants**

* A package is always **self-describing**: the receiving agent can validate
  it without contacting the producer.
* A package is **immutable from the consumer's perspective** — the consumer
  may copy and replace, but never mutates fields on the original.
* A package **never contains AI client objects, file handles, or
  provider-specific state**.

---

## 5. Dependency injection

* Every agent is constructed with a `Config` dataclass and a set of
  collaborator objects. `produce()` / `execute()` performs **no
  instantiation**.
* Collaborators are exposed as **`Protocol` types** (`@runtime_checkable`)
  with sensible default implementations.
* Concrete classes (e.g. `DefaultAssetRanker`) are pure, side-effect-free,
  and unit-testable in isolation.
* Adding a new provider / search backend / ranker / cache is **one new
  adapter** plus a single constructor argument on the agent.

---

## 6. Asset Agent — domain rules (this iteration)

The Asset Agent owns everything between "the script is written" and "the
editor is handed media". Its sole deliverable is an `AssetPackage`.

### 6.1 Inputs

* `ProductionPlan`
* `KnowledgePackage`
* `ScriptPackage`
* `UserPreferences` (voice, palette, budget, no-go list)
* `PlatformSpec` (target platform, aspect ratio, max resolution)
* `Budget` (USD / time / item-count caps)
* `LicensePolicy` (allowed license classes, region restrictions)
* `QualityRequirements` (min resolution, min duration, no-blur, etc.)

### 6.2 Outputs — `AssetPackage`

```
AssetPackage
├── created_at, schema_version, plan_id, script_id
├── global_assets        # music, sfx, voice, logo, fonts, luts
├── scenes: list[SceneAssets]
│     └── SceneAssets
│         ├── scene_index
│         ├── required: list[AssetRequirement]
│         ├── selected: dict[AssetKind, AssetCandidate]
│         ├── alternatives: dict[AssetKind, list[AssetCandidate]]
│         ├── scores: dict[AssetKind, QualityScore]
│         ├── downloads: dict[AssetKind, DownloadStatus]
│         ├── license: dict[AssetKind, LicenseInfo]
│         ├── metadata: dict[AssetKind, AssetMetadata]
│         └── validation: ValidationReport
├── thumbnail_assets: list[AssetCandidate]
├── generation_log: list[GenerationEvent]
└── validation: ValidationReport
```

### 6.3 Hard rules

* **No video editing**, **no script mutation**, **no upload**.
* **No hard-coded provider** — every provider sits behind a Protocol.
* **Pluggable cache** — memory, disk, Redis, or cloud via the
  `AssetCache` Protocol. Hash-based dedup is mandatory.
* **Atomic downloads** — `.tmp` + `os.replace`; failed downloads never
  leave half-written files.
* **License always carried** — every asset ships with source, author,
  license, attribution, commercial flag, modification flag, expiration.
* **Async-ready** — every public method is synchronous today but uses no
  blocking assumptions that would prevent an async rewrite; HTTP
  collaborators may be swapped for `httpx.AsyncClient` adapters later.

### 6.4 Matching pipeline (per scene)

1. `AssetPlanner` derives `AssetRequirement`s for the scene.
2. `AssetSearcher` fans the requirement out to every registered
   `StockMediaProvider` in parallel, then to the `AssetGenerator` for
   any unfilled gaps.
3. `AssetDeduplicator` removes near-duplicates via
   `SimilarityDetector` (perceptual hash for media, audio fingerprint
   for audio).
4. `AssetRanker` scores every candidate with `QualityScorer`.
5. `AssetValidator` enforces hard rules (license policy, min
   resolution, duration, budget).
6. The best legal candidate is selected; alternates are kept ranked.
7. `AssetDownloader` pulls the selected candidates atomically and
   records `DownloadStatus`.
8. The scene's `SceneAssets` is sealed into the final `AssetPackage`.

### 6.5 Quality scoring dimensions

`QualityScorer` produces a weighted aggregate in `[0, 1]` across:

* resolution
* aspect-ratio match
* frame rate (video)
* visual relevance vs. requirement
* scene / shot similarity
* motion quality
* color / mood compatibility
* audio quality (snr, sample rate, dynamic range)
* duration vs. requirement
* license compatibility
* predicted audience engagement

### 6.6 License model

`LicenseInfo` always carries: `kind`, `source`, `author`, `attribution`,
`commercial_use`, `modifications`, `expiration_at`, `url`. `LicenseChecker`
is the single authority on whether a candidate is allowed under the active
`LicensePolicy`.

### 6.7 Cache model

* Every successful download writes through `AssetCache.set(key, blob)`.
* Every cache lookup is keyed by a stable content hash where possible.
* The cache layer is fully opaque to the agent — swapping memory for
  Redis or S3 is a single constructor argument.

---

## 7. Error-handling conventions

* Every agent defines a `*Error` base exception (e.g. `AssetError`).
* Sub-exceptions inherit the base. The pipeline catches them at the
  stage boundary and converts to `StageExecutionError` with `stage`
  and `cause`.
* I/O errors, validation errors, and provider errors are distinct
  subclasses; callers can branch on them.
* Errors are **logged at the boundary** with full context (execution id,
  agent name, requirement id, candidate id, provider, attempt number).

---

## 8. Logging conventions

* Module loggers are `logging.getLogger("app.<module>")`.
* Log lines are key=value style and grep-friendly.
* Every public method logs entry, exit, and every external call
  (provider, AI, download, cache).
* No `print()`. No module-level side effects.

---

## 9. Naming conventions

* Files: `snake_case.py` under the corresponding package
  (`app/agents/asset_agent.py`).
* Classes: `PascalCase`. Suffixes:
  * `Config`           — frozen runtime config.
  * `Package`          — top-level output of an agent.
  * `Engine`           — orchestrator that talks to AI / IO.
  * `*AIPlanner`       — AI-backed planner.
  * `Default*`         — pure, deterministic default implementation.
  * `*Provider`        — external service adapter.
  * `*Searcher`        — domain-specific searcher.
  * `*Cache`           — caching strategy.
  * `*Ranker`          — ranking strategy.
  * `*Validator`       — validation strategy.
  * `*Scorer`          — scoring strategy.
* Methods: `snake_case`. Verbs first, no abbreviations.
* Public surface: every name in `__all__` is part of the public API
  and subject to backward-compatibility discipline.

---

## 10. Dependency rules (who may call whom)

```
planner            → (nothing)
research           → planner
script             → planner, research
asset              → planner, research, script
editor             → script, asset
reviewer           → script, asset, editor
publisher          → editor, reviewer
```

* Forward-only. No backward edges.
* Shared utilities (hash, IO, retry) live in `app.utils` and may be
  imported by anyone.
* The brain (`app.brain.ai_client`) is the **only** module that talks
  to model providers. Agents depend on the *interface* it exposes,
  never on a specific provider.

---

## 11. Testing and serialization

* Every package is JSON-serializable through `to_dict()` / `from_dict()`.
* Round-trip tests are required for every package (`assert pkg ==
  Package.from_dict(pkg.to_dict())` or equivalent).
* Every collaborator is a Protocol with a default implementation that
  can be substituted in tests with a stub.

---

## 12. Future direction (recorded, not promised)

* Async I/O via `httpx.AsyncClient` adapters.
* Ray / Dask distribution for fan-out search.
* Vector-store asset discovery via embeddings.
* Per-brand asset libraries with their own license policies.
* Reviewer Agent that consumes `AssetPackage` + the rendered video.
