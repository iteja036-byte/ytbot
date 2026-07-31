# E2E Wan ComfyUI Generation — Verification Report

- [PASS] provider.health_check() against running server — latency_ms=36.44
- [PASS] scene marked COMPLETE
- [PASS] output written inside pipeline output dir
- [PASS] download verification: file bytes match server payload
- [PASS] GeneratedVideo attached to PipelineContext
- [PASS] workflow template loaded & submitted
- [PASS] GeneratedVideo provenance fields populated — output=/tmp/ytbot_verify_njxzas_x/result.mp4 bytes=25
- [PASS] all progress phases emitted — workflow_creation,workflow_creation,upload,queued,processing,downloading,complete
- [PASS] phase ordering preserved

Progress phases observed: workflow_creation, workflow_creation, upload, queued, processing, downloading, complete
Generated video: /tmp/ytbot_verify_njxzas_x/result.mp4
Event count: 7
Mock ComfyUI endpoint: http://127.0.0.1:32913
Output directory: /tmp/ytbot_verify_njxzas_x

## Result: PASS

Generated 2026-07-31 15:06:03 UTC
