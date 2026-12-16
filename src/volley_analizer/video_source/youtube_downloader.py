"""YouTube video downloader used by the Video Analysis window.

Downloads a YouTube video via the ``yt-dlp`` Python API. Prefers a single
H.264/mp4 file up to 1080p; with ffmpeg installed, separate video+audio
streams are merged automatically. The default destination is the
project-level ``downloads/youtube`` directory.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

# Project-level default download directory (never data/, output/, runs/).
DEFAULT_DOWNLOAD_DIR = Path(__file__).resolve().parents[3] / "downloads" / "youtube"

ProgressCallback = Callable[[int, Optional[int], str], None]

# Prefer H.264/mp4 up to max_height, then any mp4, then any best muxed stream.
# With ffmpeg available yt-dlp merges separate video+audio streams into a
# single mp4; the progressive "best[...]" guards still let the download work
# without ffmpeg when a progressive single file is available.
_DEFAULT_FORMAT = (
    "bestvideo[ext=mp4][vcodec^=avc1][height<={max_height}]/"
    "bestvideo[ext=mp4][height<={max_height}]/"
    "bestvideo[ext=mp4]/"
    "bestvideo[ext=webm][height<={max_height}]/"
    "bestvideo[ext=webm]/"
    "bestvideo[height<={max_height}]/"
    "bestvideo/"
    "best[ext=mp4][height<={max_height}]/"
    "best[ext=mp4]/"
    "best[ext=webm]/best"
)

_ALLOWED_FILENAME = re.compile(r"[^\w\-. ]+")
_MAX_FILENAME_LEN = 120


class YouTubeDownloadError(Exception):
    """Raised when a YouTube video cannot be downloaded."""


def _load_yt_dlp():
    try:
        import yt_dlp
    except ImportError as exc:
        raise YouTubeDownloadError(
            "Il modulo yt-dlp non è installato. Esegui: venv/bin/pip install yt-dlp"
        ) from exc
    return yt_dlp


def extract_video_id(url: str) -> str:
    """Extract the 11-char video id from a YouTube URL (best effort)."""
    match = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([\w-]{6,})", url)
    if match:
        return match.group(1)
    token = re.split(r"[?&#/]", (url or "").strip().rstrip("/"))[-1]
    return token or "video"


def sanitize_title(title: str) -> str:
    """Reduce a video title to a safe, readable filename fragment."""
    cleaned = _ALLOWED_FILENAME.sub("", title or "").strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "video_youtube"
    return cleaned[:_MAX_FILENAME_LEN].rstrip()


def _find_existing(dest_dir: Path, video_id: str) -> Path | None:
    """Return an already-downloaded file for this video id, if any."""
    if not dest_dir.is_dir():
        return None
    matches = [p for p in dest_dir.iterdir() if p.is_file() and video_id in p.stem]
    if not matches:
        return None
    return max(matches, key=lambda p: p.stat().st_mtime)


def _probe_title(yt_dlp, url: str) -> str:
    """Fetch metadata (title) without downloading anything."""
    options = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # yt_dlp.utils.DownloadError etc.
        raise YouTubeDownloadError(f"Impossibile leggere le info del video: {exc}") from exc
    if not info:
        raise YouTubeDownloadError("Nessuna informazione disponibile per questo video.")
    return str(info.get("title") or "video_youtube")


def download_youtube(
    url: str,
    dest_dir: Path | None = None,
    progress_cb: ProgressCallback | None = None,
    max_height: int = 1080,
) -> Path:
    """Download a YouTube video into ``dest_dir``.

    Prefers a single file (H.264/mp4 up to ``max_height``); with ffmpeg
    installed, separate video+audio streams are merged automatically into a
    single mp4. Returns the path of the downloaded (or previously existing)
    file. Raises :class:`YouTubeDownloadError` on failure. ``progress_cb`` is
    called as ``progress_cb(bytes_done, bytes_total_or_None, status)``.
    """
    url = (url or "").strip()
    if not url:
        raise YouTubeDownloadError("URL YouTube non valido o vuoto.")

    yt_dlp = _load_yt_dlp()
    dest_dir = Path(dest_dir) if dest_dir is not None else DEFAULT_DOWNLOAD_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)

    video_id = extract_video_id(url)

    existing = _find_existing(dest_dir, video_id)
    if existing is not None:
        if progress_cb is not None:
            progress_cb(existing.stat().st_size, existing.stat().st_size, "finished")
        return existing

    title = _probe_title(yt_dlp, url)
    base_name = f"{sanitize_title(title)} [{video_id}]"

    def _progress_hook(data):
        if progress_cb is None:
            return
        status = "finished" if data.get("status") == "finished" else "downloading"
        total = data.get("total_bytes") or data.get("total_bytes_estimate")
        progress_cb(int(data.get("downloaded_bytes") or 0), total, status)

    fmt = _DEFAULT_FORMAT.format(max_height=max_height)
    options = {
        "format": fmt,
        "outtmpl": str(dest_dir / f"{base_name}.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_progress_hook],
        # With ffmpeg installed, separate video+audio streams are merged into
        # a single mp4 (see _DEFAULT_FORMAT). Without ffmpeg only progressive
        # single-file formats can be delivered, and an adaptive-only video
        # produces a clear ffmpeg error below.
        "merge_output_format": "mp4",
        "overwrites": False,
    }

    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])
    except Exception as exc:
        message = str(exc)
        lowered = message.lower()
        if "ffmpeg" in lowered or "postprocessing" in lowered:
            raise YouTubeDownloadError(
                "Il video è disponibile solo in formati adattivi (audio e video "
                "separati) e serve ffmpeg per unirli. Installa ffmpeg e riprova:\n"
                "sudo apt install ffmpeg"
            ) from exc
        if "is not a valid url" in lowered or "unsupported url" in lowered:
            raise YouTubeDownloadError(f"URL YouTube non valido: {url}") from exc
        raise YouTubeDownloadError(f"Download YouTube fallito: {message}") from exc

    result = _find_existing(dest_dir, video_id)
    if result is None:
        raise YouTubeDownloadError(
            "Download terminato ma il file non è stato trovato nella cartella di destinazione."
        )
    return result
