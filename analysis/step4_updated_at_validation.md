# Step 4 Validation: `updated_at` Implementation

## Changes Applied

### `app/pipeline/pipeline.py`

**Timestamp helper** (line 1254):
- `_utc_now_iso()` now produces `YYYY-MM-DDTHH:MM:SS.ffffffZ` (microsecond precision, explicit 'Z' suffix)

**Field declaration** (line 216):
- `updated_at: str = ""` added to `PipelineContext` — defaults to empty string for legacy checkpoint backward compat

**`bootstrap()`** (line 227):
- Calls `_utc_now_iso()` once, assigns to both `started_at` and `updated_at`

**`with_stage_started()`** (line 234):
- Added `updated_at=_utc_now_iso()` in `replace()` kwargs

**`with_stage_completed()`** (line 239):
- Calls `_utc_now_iso()` once, assigns to both `last_completed_at` and `updated_at`

**`with_stage_skipped()`** (line 261):
- Added `updated_at=_utc_now_iso()` in `replace()` kwargs

**`with_stage_failed()`** (line 270):
- Added `updated_at=_utc_now_iso()` in `replace()` kwargs

**`with_warning()`** (line 279):
- Added `updated_at=_utc_now_iso()` in `replace()` kwargs

**`to_dict()`** (line 282):
- Added `"updated_at": self.updated_at` to output dict

### `app/pipeline/executor.py`

**`_context_from_dict()`** (line 142):
- Added `updated_at=data.get("updated_at", "")` — defaults to empty string for legacy checkpoints

## Validation Results (all passed)

| Test | Assertion | Status |
|---|---|---|
| Timestamp format | Ends with `Z`, contains `T`, length 27 (`YYYY-MM-DDTHH:MM:SS.ffffffZ`) | PASS |
| Bootstrap | `started_at == updated_at`, both end with `Z` | PASS |
| `with_stage_started` | `updated_at` changes from previous | PASS |
| `with_stage_completed` | `updated_at` changes from previous | PASS |
| `with_stage_skipped` | `updated_at` changes from previous | PASS |
| `with_stage_failed` | `updated_at` changes from previous | PASS |
| `with_warning` | `updated_at` changes from previous | PASS |
| `to_dict()` | Key `"updated_at"` present, value matches field | PASS |
| Checkpoint round-trip | `_context_from_dict(to_dict())` preserves `updated_at` exactly | PASS |
| Legacy backward compat | Missing `updated_at` key defaults to `""` | PASS |
