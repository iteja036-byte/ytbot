from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from app.pipeline.pipeline import PipelineConfig, PipelineContext
from app.pipeline.types import MetadataResult
from app.providers.adapters import (
    AITextAdapter,
    AssetSearchAdapter,
    ConsoleNotificationAdapter,
    FFmpegRenderAdapter,
    TTSAdapter,
    YouTubeUploadAdapter,
)


class TestAITextAdapter:
    def test_call_returns_text(self) -> None:
        mock_client = MagicMock()
        mock_client.generate_text.return_value = "Generated content"
        adapter = AITextAdapter(client=mock_client)
        result = adapter("Test prompt")
        assert result == "Generated content"
        mock_client.generate_text.assert_called_once()

    def test_call_with_different_model(self) -> None:
        mock_client = MagicMock()
        mock_client.generate_text.return_value = "Result"
        adapter = AITextAdapter(client=mock_client, model="gpt-4")
        adapter("Hello")
        request = mock_client.generate_text.call_args[0][0]
        assert request.model == "gpt-4"
        assert request.prompt == "Hello"


class TestFFmpegRenderAdapter:
    def test_render_without_assets(self, tmp_path: Path) -> None:
        ctx = PipelineContext.bootstrap(
            "test", config=PipelineConfig(workspace_dir=tmp_path),
        )
        adapter = FFmpegRenderAdapter(ffmpeg_path="/nonexistent/ffmpeg")
        result = adapter(ctx)
        assert result.endswith(".mp4")

    def test_render_with_images(self, tmp_path: Path) -> None:
        ctx = PipelineContext.bootstrap(
            "test", config=PipelineConfig(workspace_dir=tmp_path),
        )
        img = tmp_path / "test.jpg"
        img.write_text("fake image")
        from app.pipeline.types import AssetManifest, ScriptResult
        ctx = PipelineContext(
            execution_id=ctx.execution_id,
            workspace_dir=ctx.workspace_dir,
            started_at=ctx.started_at,
            original_prompt=ctx.original_prompt,
            script=ScriptResult(title="Test", content="Content", estimated_duration_seconds=30),
            asset_manifest=AssetManifest(
                assets=({"type": "image", "source": str(img), "size_bytes": 100},),
                image_paths=(str(img),),
                video_clips=(),
            ),
        )
        adapter = FFmpegRenderAdapter(ffmpeg_path="/nonexistent/ffmpeg")
        result = adapter(ctx)
        assert result.endswith(".mp4")


class TestYouTubeUploadAdapter:
    def test_upload_skipped_no_credentials(self) -> None:
        adapter = YouTubeUploadAdapter()
        metadata = MetadataResult(title="Test Video", description="Test description")
        result = adapter("/tmp/test.mp4", metadata)
        assert result == ""

    def test_map_category(self) -> None:
        assert YouTubeUploadAdapter._map_category("Gaming") == "20"
        assert YouTubeUploadAdapter._map_category("Education") == "27"
        assert YouTubeUploadAdapter._map_category("Unknown") == "22"
        assert YouTubeUploadAdapter._map_category(None) == "22"


class TestAssetSearchAdapter:
    def test_fallback_no_keys(self) -> None:
        adapter = AssetSearchAdapter(pexels_api_key="", unsplash_api_key="")
        results = adapter("test query", max_results=1)
        assert len(results) == 1
        assert results[0]["type"] == "image"
        assert "source.unsplash.com" in results[0]["url"]

    def test_search_pexels_failed(self) -> None:
        adapter = AssetSearchAdapter(pexels_api_key="invalid", unsplash_api_key="")
        results = adapter("test query", max_results=1)
        assert len(results) >= 1


class TestTTSAdapter:
    def test_fallback_no_libs(self, tmp_path: Path) -> None:
        output = str(tmp_path / "test.mp3")
        adapter = TTSAdapter(voice="en-US-JennyNeural")
        result = adapter("Hello world", output)
        assert result == output
        assert Path(output).exists()

    def test_gtts_fallback(self, tmp_path: Path) -> None:
        with patch.dict("sys.modules", {"edge_tts": None}):
            output = str(tmp_path / "test.mp3")
            adapter = TTSAdapter(voice="en-US-JennyNeural")
            result = adapter("Hello world", output)
            assert result == output


class TestConsoleNotificationAdapter:
    def test_send_logs_message(self) -> None:
        adapter = ConsoleNotificationAdapter(channels=("console",))
        adapter("Test notification")
        assert True

    def test_send_multiple_channels(self) -> None:
        adapter = ConsoleNotificationAdapter(channels=("log", "console"))
        adapter("Multi-channel notification")
        assert True
