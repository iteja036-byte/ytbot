# E2E Wan ComfyUI Generation — Verification Report

- [PASS] provider.health_check() against running server — latency_ms=42.04
- [PASS] scene marked COMPLETE
- [PASS] output written inside pipeline output dir
- [PASS] download verification: file bytes match server payload
- [PASS] GeneratedVideo attached to PipelineContext
- [PASS] workflow template loaded & submitted
- [PASS] GeneratedVideo provenance fields populated — output=/tmp/ytbot_verify_f0iuhl6h/result.mp4 bytes=35664
- [PASS] all progress phases emitted — workflow_creation,workflow_creation,upload,queued,processing,downloading,complete
- [PASS] phase ordering preserved

Progress phases observed: workflow_creation, workflow_creation, upload, queued, processing, downloading, complete
Generated video: /tmp/ytbot_verify_f0iuhl6h/result.mp4
Event count: 7
Mock ComfyUI endpoint: http://127.0.0.1:46081
Output directory: /tmp/ytbot_verify_f0iuhl6h

## Result: PASS

Generated 2026-08-05 13:25:31 UTC
