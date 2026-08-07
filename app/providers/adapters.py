from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from typing import Any

from app.brain.ai_client import AIClient, GenerationRequest
from app.pipeline.pipeline import PipelineContext, write_silent_mp3
from app.pipeline.types import MetadataResult

_LOG = logging.getLogger("app.providers.adapters")

_HERE = Path(__file__).resolve().parent


class AITextAdapter:
    """Produces text for Research, Script, and Metadata stages via AIClient."""

    def __init__(
        self,
        client: AIClient | None = None,
        model: str | None = None,
        max_retries: int = 3,
        timeout: float = 120.0,
    ) -> None:
        self._client = client or AIClient()
        self._model = model
        self._max_retries = max_retries
        self._timeout = timeout

    def __call__(self, prompt: str) -> str:
        request = GenerationRequest(
            prompt=prompt,
            model=self._model,
            max_tokens=4096,
            temperature=0.7,
        )
        return self._client.generate_text(request)


class FFmpegRenderAdapter:
    """Assembles the final video using FFmpeg from the pipeline context."""

    def __init__(self, ffmpeg_path: str = "ffmpeg", timeout: int = 600) -> None:
        self._ffmpeg = ffmpeg_path
        self._timeout = timeout

    def __call__(self, context: PipelineContext) -> str:
        output_dir = context.workspace_dir
        output_dir.mkdir(parents=True, exist_ok=True)
        output = str(output_dir / f"{context.execution_id}.mp4")

        manifest = context.asset_manifest
        if manifest and (manifest.image_paths or manifest.video_clips):
            inputs: list[str] = []
            filter_parts: list[str] = []
            idx = 0
            for img in manifest.image_paths[:10]:
                inputs.extend(["-loop", "1", "-i", img])
                dur = max(3, (context.script.estimated_duration_seconds if context.script else 30) // max(1, len(manifest.image_paths)))
                filter_parts.append(f"[{idx}]scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,trim=duration={dur}[v{idx}]")
                idx += 1
            for clip in manifest.video_clips[:5]:
                inputs.extend(["-i", clip])
                filter_parts.append(f"[{idx}]scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1[v{idx}]")
                idx += 1

            if idx == 0:
                inputs = ["-f", "lavfi", "-i", "color=c=black:s=1920x1080:d=5"]
                filter_parts = ["[0]trim=duration=5[v0]"]
                idx = 1

            concat_input = "".join(f"[v{i}]" for i in range(idx))
            filter_parts.append(f"{concat_input}concat=n={idx}:v=1:a=0[v]")
            filter_complex = ";".join(filter_parts)

            cmd = [self._ffmpeg, "-y"] + inputs + [
                "-filter_complex", filter_complex,
                "-map", "[v]",
                "-c:v", "libx264", "-preset", "fast", "-crf", "23",
                "-pix_fmt", "yuv420p",
                "-shortest",
                output,
            ]
        else:
            cmd = [self._ffmpeg, "-y",
                   "-f", "lavfi", "-i", "color=c=black:s=1920x1080:d=5",
                   "-c:v", "libx264", "-preset", "fast",
                   "-pix_fmt", "yuv420p",
                   output]

        _LOG.info("ffmpeg cmd=%s", " ".join(str(c) for c in cmd))
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=self._timeout)
            if r.returncode != 0:
                _LOG.warning("ffmpeg stderr=%s", r.stderr[:500])
        except FileNotFoundError:
            raise FileNotFoundError(
                f"ffmpeg not found at {self._ffmpeg}; "
                "video compilation requires ffmpeg to be installed"
            )
        except subprocess.TimeoutExpired:
            _LOG.warning("ffmpeg timed out after %ds", self._timeout)

        return output


class YouTubeUploadAdapter:
    """Uploads a video to YouTube using the Data API v3."""

    def __init__(
        self,
        client_secrets_path: str | None = None,
        credentials_path: str | None = None,
    ) -> None:
        self._client_secrets = client_secrets_path or os.getenv("YT_CLIENT_SECRETS")
        self._credentials = credentials_path or os.getenv("YT_CREDENTIALS_PATH")

    def __call__(self, video_path: str, metadata: MetadataResult) -> str:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
            from googleapiclient.http import MediaFileUpload
        except ImportError as exc:
            _LOG.warning("youtube.upload skipped — google-api-python-client not installed: %s", exc)
            return ""

        SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]

        creds = None
        if self._credentials and Path(self._credentials).exists():
            import json
            creds = Credentials.from_authorized_user_file(self._credentials, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif self._client_secrets and Path(self._client_secrets).exists():
                flow = InstalledAppFlow.from_client_secrets_file(self._client_secrets, SCOPES)
                creds = flow.run_local_server(port=0)
            else:
                _LOG.warning("youtube.upload skipped — no credentials available")
                return ""

            if self._credentials:
                import json
                Path(self._credentials).parent.mkdir(parents=True, exist_ok=True)
                Path(self._credentials).write_text(creds.to_json())

        try:
            youtube = build("youtube", "v3", credentials=creds)
            body = {
                "snippet": {
                    "title": metadata.title[:100],
                    "description": metadata.description[:5000],
                    "tags": list(metadata.tags)[:500] if metadata.tags else [],
                    "categoryId": self._map_category(metadata.category),
                },
                "status": {
                    "privacyStatus": "public",
                    "selfDeclaredMadeForKids": False,
                },
            }
            media = MediaFileUpload(video_path, chunksize=-1, resumable=True)
            request = youtube.videos().insert(
                part="snippet,status",
                body=body,
                media_body=media,
            )
            response = request.execute()
            video_id: str = response.get("id", "")
            _LOG.info("youtube.upload.success video_id=%s", video_id)
            return video_id
        except Exception as exc:
            _LOG.error("youtube.upload.failed error=%s", exc)
            return ""

    @staticmethod
    def _map_category(category: str | None) -> str:
        mapping = {
            "Gaming": "20",
            "Music": "10",
            "Howto & Style": "26",
            "Education": "27",
            "Science & Technology": "28",
            "Travel & Events": "19",
            "Entertainment": "24",
            "News & Politics": "25",
            "Film & Animation": "1",
            "Autos & Vehicles": "2",
            "Comedy": "23",
            "People & Blogs": "22",
            "Pets & Animals": "15",
            "Sports": "17",
        }
        return mapping.get(category or "", "22")


class AssetSearchAdapter:
    """Searches Pexels/Unsplash for free stock images and videos."""

    def __init__(
        self,
        pexels_api_key: str | None = None,
        unsplash_api_key: str | None = None,
        download_dir: str | None = None,
    ) -> None:
        self._pexels_key = pexels_api_key or os.getenv("PEXELS_API_KEY", "")
        self._unsplash_key = unsplash_api_key or os.getenv("UNSPLASH_API_KEY", "")
        self._download_dir = download_dir or os.getenv("ASSET_DOWNLOAD_DIR", "")

    def __call__(self, query: str, max_results: int = 2) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []

        if self._pexels_key:
            results.extend(self._search_pexels(query, max_results))

        if not results and self._unsplash_key:
            results.extend(self._search_unsplash(query, max_results))

        if not results:
            _LOG.info("asset.search_fallback query=%s max_results=%d", query, max_results)
            fallback_url = f"https://source.unsplash.com/1920x1080/?{query.replace(' ', '+')}"
            if self._download_dir:
                local_path = self._download_file(fallback_url, label=query)
            else:
                local_path = fallback_url
            results.append({
                "type": "image",
                "url": fallback_url,
                "path": local_path,
                "size": 0,
            })

        return results[:max_results]

    def _search_pexels(self, query: str, max_results: int) -> list[dict[str, Any]]:
        import urllib.request
        import json as _json
        from urllib.parse import quote

        url = f"https://api.pexels.com/v1/search?query={quote(query)}&per_page={max_results}"
        req = urllib.request.Request(url, headers={"Authorization": self._pexels_key, "User-Agent": "YTBot/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = _json.loads(resp.read().decode())
            results: list[dict[str, Any]] = []
            for photo in data.get("photos", [])[:max_results]:
                src = photo.get("src", {})
                download_url = src.get("large", src.get("original", ""))
                downloaded = self._download_file(download_url) if self._download_dir else download_url
                results.append({
                    "type": "image",
                    "url": download_url,
                    "path": downloaded,
                    "size": photo.get("width", 0) * photo.get("height", 0),
                    "source": "pexels",
                    "attribution": photo.get("photographer", ""),
                })
            return results
        except Exception as exc:
            _LOG.warning("pexels.search.failed query=%s error=%s", query, exc)
            return []

    def _search_unsplash(self, query: str, max_results: int) -> list[dict[str, Any]]:
        import urllib.request
        import json as _json
        from urllib.parse import quote

        url = f"https://api.unsplash.com/search/photos?query={quote(query)}&per_page={max_results}"
        req = urllib.request.Request(url, headers={"Authorization": f"Client-ID {self._unsplash_key}"})
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = _json.loads(resp.read().decode())
            results: list[dict[str, Any]] = []
            for photo in data.get("results", [])[:max_results]:
                urls = photo.get("urls", {})
                download_url = urls.get("regular", urls.get("raw", ""))
                downloaded = self._download_file(download_url) if self._download_dir else download_url
                results.append({
                    "type": "image",
                    "url": download_url,
                    "path": downloaded,
                    "size": photo.get("width", 0) * photo.get("height", 0),
                    "source": "unsplash",
                    "attribution": photo.get("user", {}).get("name", ""),
                })
            return results
        except Exception as exc:
            _LOG.warning("unsplash.search.failed query=%s error=%s", query, exc)
            return []

    def _download_file(self, url: str, label: str = "") -> str:
        import urllib.request
        dest_dir = Path(self._download_dir)
        dest_dir.mkdir(parents=True, exist_ok=True)
        filename = url.split("/")[-1].split("?")[0] or "asset.jpg"
        dest = dest_dir / filename
        if not dest.exists():
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "YTBot/1.0"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    data = resp.read()
                if len(data) == 0:
                    raise IOError("downloaded file is empty")
                dest.write_bytes(data)
            except Exception as exc:
                _LOG.warning("download.failed url=%s error=%s", url, exc)
                return self._generate_placeholder(dest, label)
        return str(dest)

    @staticmethod
    def _generate_placeholder(dest: Path, label: str = "") -> str:
        try:
            from PIL import Image, ImageDraw
            img = Image.new("RGB", (1920, 1080), (30, 41, 59))
            draw = ImageDraw.Draw(img)
            text = label.replace("+", " ").title() if label else "Video Asset"
            bbox = draw.textbbox((0, 0), text, font=None)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            draw.text(((1920 - tw) // 2, (1080 - th) // 2), text, fill=(148, 163, 184))
            dest = dest.with_suffix(".jpg")
            img.save(dest, "JPEG", quality=85)
            _LOG.info("placeholder.generated path=%s label=%s", dest, label or "none")
            return str(dest)
        except Exception as exc:
            _LOG.warning("placeholder.failed error=%s", exc)
            fallback = f"{dest}.jpg"
            Path(fallback).write_text("")
            return fallback


class TTSAdapter:
    """Generates voiceover audio using edge-tts or gTTS."""

    def __init__(self, voice: str = "en-US-JennyNeural", timeout: int = 120) -> None:
        self._voice = voice
        self._timeout = timeout

    def __call__(self, text: str, output_path: str) -> str:
        try:
            import edge_tts
            import asyncio

            communicate = edge_tts.Communicate(text, self._voice)
            asyncio.run(communicate.save(output_path))
            _LOG.info("tts.success output=%s voice=%s", output_path, self._voice)
            return output_path
        except ImportError:
            _LOG.info("edge-tts not available, trying gTTS")
        except Exception as exc:
            _LOG.warning("edge-tts failed error=%s", exc)

        try:
            from gtts import gTTS
            tts = gTTS(text, lang="en")
            tts.save(output_path)
            _LOG.info("tts.success(gTTS) output=%s", output_path)
            return output_path
        except ImportError:
            _LOG.warning("gTTS not available either — creating placeholder audio")
        except Exception as exc:
            _LOG.warning("gTTS failed error=%s", exc)

        return write_silent_mp3(output_path)


class ConsoleNotificationAdapter:
    """Sends notifications to the console and log."""

    def __init__(self, channels: tuple[str, ...] = ("log", "console")) -> None:
        self._channels = channels

    def __call__(self, message: str) -> None:
        if "console" in self._channels:
            print(f"[ytbot] {message}")
        if "log" in self._channels:
            _LOG.info("notification: %s", message)
