"""
Ingestion (stage 1).

Pulls a Twitch VOD's audio and chat to local disk and preps them for detection.
Wraps two external command-line tools you install once:

  - TwitchDownloaderCLI  (https://github.com/lay295/TwitchDownloader) — VOD + chat
  - ffmpeg               — decode the audio to a 16 kHz mono WAV for loudness analysis

IMPORTANT: Twitch VODs expire (7 days regular, 14 affiliate, 60 partner/Prime), then
they're deleted. Run ingestion on a timer right after each stream — a missed VOD is gone.
There is no official VOD download API; TwitchDownloaderCLI is the maintained path, and
final published clips should be produced through Twitch's official clip-creation API
(see clip_export.py) by an account that's an editor on the channel.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

TDL = "TwitchDownloaderCLI"   # override with full path if not on PATH


@dataclass
class Ingested:
    vod_id: str
    video_mp4: Path
    audio_wav: Path
    chat_json: Path
    vod_url: str


def check_tools() -> list[str]:
    """Return a list of missing required tools (empty list = all good)."""
    missing = []
    if shutil.which(TDL) is None:
        missing.append(TDL)
    if shutil.which("ffmpeg") is None:
        missing.append("ffmpeg")
    return missing


def parse_vod_id(url_or_id: str) -> str:
    """Accept a full VOD URL or a bare numeric ID and return the ID."""
    s = str(url_or_id).strip()
    if s.isdigit():
        return s
    m = re.search(r"/videos/(\d+)", s)
    if m:
        return m.group(1)
    m = re.search(r"(\d{6,})", s)
    if m:
        return m.group(1)
    raise ValueError(f"Could not find a VOD id in: {url_or_id!r}")


def _run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"command failed ({' '.join(cmd[:2])}...):\n{proc.stderr[-2000:]}")


def download_chat(vod_id: str, out_dir: Path) -> Path:
    """Download VOD chat replay as JSON (TwitchDownloader handles the GraphQL endpoint)."""
    out = out_dir / f"{vod_id}_chat.json"
    _run([TDL, "chatdownload", "--id", vod_id, "--embed-images", "false",
          "-o", str(out)])
    return out


def download_video(vod_id: str, out_dir: Path) -> Path:
    """Download the full VOD video (mp4) — kept so approved clips can be cut from it."""
    mp4 = out_dir / f"{vod_id}.mp4"
    _run([TDL, "videodownload", "--id", vod_id, "-o", str(mp4)])
    return mp4


def extract_audio(video_mp4: Path, out_dir: Path) -> Path:
    """Transcode the VOD audio to a 16 kHz mono WAV for transcription + loudness analysis."""
    wav = out_dir / f"{video_mp4.stem}.wav"
    _run(["ffmpeg", "-y", "-i", str(video_mp4), "-ac", "1", "-ar", "16000", str(wav)])
    return wav


def ingest(vod_url_or_id: str, out_dir: str | Path = "vods") -> Ingested:
    """Full stage-1 ingest for one VOD. Returns paths the rest of the pipeline consumes."""
    missing = check_tools()
    if missing:
        raise RuntimeError(
            "Missing required tools: " + ", ".join(missing) +
            ". Install TwitchDownloaderCLI (github.com/lay295/TwitchDownloader) and ffmpeg."
        )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    vod_id = parse_vod_id(vod_url_or_id)
    chat = download_chat(vod_id, out)
    video = download_video(vod_id, out)
    audio = extract_audio(video, out)
    return Ingested(
        vod_id=vod_id,
        video_mp4=video,
        audio_wav=audio,
        chat_json=chat,
        vod_url=f"https://www.twitch.tv/videos/{vod_id}",
    )
