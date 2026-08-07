# Video Generation Field Trace: SceneContract → Wan ComfyUI Workflow

Traces every field that survives from the scene planning contract through to a
real generated video, per the migration task "replace placeholder scene
generation with REAL AI generated scenes".

## 1. SceneContract → VideoGenerationRequest

`app/pipeline/pipeline.py` → `VideoGenerationStage._generate_with_provider()`
(`pipeline.py:1004` in the `_run()` coroutine).

Only **four** `SceneContract` fields survive into the request:

| SceneContract field | Request field            | Expression (`pipeline.py:1007-1009`)               |
|---------------------|--------------------------|----------------------------------------------------|
| `scene_id`          | `scene_id`               | `scene.scene_id`                                   |
| `optimized_prompt` / `visual_prompt` / `prompt` | `prompt`   | `scene.optimized_prompt or scene.visual_prompt or scene.prompt` |
| `negative_prompt`   | `negative_prompt`        | `scene.negative_prompt or ""`                      |
| `estimated_duration_seconds` | `duration_seconds` | `max(1, scene.estimated_duration_seconds or 8)` |

`width`, `height`, and `fps` do **not** come from the scene — they are taken
from the provider's static capabilities (`pipeline.py:1016-1018`):
- `width/height = capabilities.max_resolution` → `(1920, 1080)` for Wan.
- `fps = capabilities.supported_fps[0]` → `8` for Wan (first entry).

The request is built at `pipeline.py:1011-1019`.

## 2. VideoGenerationRequest → ComfyUI workflow

`app/providers/wan_workflow_builder.py` → `WanWorkflowBuilder.build()`
(`wan_workflow_builder.py:55-119`). Only placeholders declared by the
`wan_2.1_t2v.json` template are set (others fall back to template defaults).

| Request field            | Workflow placeholder | `wan_workflow_builder.py` line |
|--------------------------|----------------------|--------------------------------|
| `prompt`                 | `prompt`             | :79                            |
| `negative_prompt`        | `negative_prompt`    | :80                            |
| `model` (or default)     | `model`              | :81-84                         |
| `lora`                   | `lora`               | :85 (empty ⇒ LoRA node removed)|
| `seed`                   | `seed`               | :86-89                         |
| `inference_steps`        | `steps`              | :90-95                         |
| `guidance_scale`         | `cfg`                | :96-101                        |
| `sampler_name`           | `sampler`            | :102                           |
| `scheduler`              | `scheduler`          | :103                           |
| `width`                  | `width`              | :104                           |
| `height`                 | `height`             | :105                           |
| `fps` / `duration_seconds` | `fps` and `duration` (frames = `seconds × fps`) | :107-112 |

`scene_id` never reaches ComfyUI; it is carried on the `VideoJobHandle`
(`provider="wan_comfyui"`, `job_id=<prompt_id>`) for correlation.

## 3. ComfyUI output → GeneratedVideo

- `POST /prompt` → `prompt_id` → `VideoJobHandle` (`wan_comfyui_provider.py:133-169`).
- Poll `GET /history/{id}` + `GET /queue` until `status.completed` (`check_status`).
- `download_result()`: `GET /history/{id}` to find `outputs.*.images[].filename`
  (`.mp4/.webm/.gif`), then `GET /view?filename=...` → writes to the pipeline
  `output_dir` (`wan_comfyui_provider.py:233-290`).
- Provenance record built at `pipeline.py:1154-1181` (`_build_generated_video`):
  `scene_id`, `output_path`, `format`, `width/height/fps/duration` (from the
  provider result), `provider`, `provider_job_id`, `seed`, `file_size_bytes`.

## 4. Verification gate (new)

After download, `verify_generated_video()` (`pipeline.py` Helpers section)
rejects outputs that are: missing/empty, <512 bytes, lacking a video stream,
invalid resolution, non-positive duration, or **solid color / static**
(two sampled frames must have luma stddev ≥ 2 and differ byte-for-byte).
A failed verification marks the scene FAILED with a typed
`ProviderGenerationError` event — never a fake pass-through.

## 5. Failure semantics (new)

- Configured provider ⇒ placeholder fallback **removed**. Any provider
  exception becomes a typed FAILED scene (`video.scene_failed` log +
  `SCENE_PROGRESS`/`FAILED` event with `error_type`/`retryable`/`message`).
- Pre-flight `health_check()` when the provider exposes one ⇒ an unreachable
  ComfyUI fails fast with "ComfyUI unreachable at <base_url>: ...".
- `MovieCompilerStage` **raises** instead of fabricating a black placeholder
  when zero scenes produced a verified video (`pipeline.py` MovieCompiler).
- `StubVideoProvider` now renders a moving `testsrc2` pattern (test-only);
  solid-color generation no longer exists anywhere in the pipeline.
