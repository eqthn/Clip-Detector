"""
Clip export.

Turns an approved candidate into a raw clip file your editors finish in their NLE.

The dependable path for a short-form agency is a local ffmpeg cut from the VOD you
already downloaded: it's exact, fast, and gives the editor real footage to work with
(not a Twitch-hosted clip). That's `export_clip` / `export_approved`.

`create_twitch_clip` is an optional convenience that makes a Twitch-hosted clip via the
official Helix API. Note its real constraints: it needs a user token with the clips:edit
scope from an account that is the broadcaster or a channel editor, and Helix clips the
recent/live broadcast rather than an arbitrary VOD offset — so for cutting specific
past-VOD moments, the ffmpeg path is what you'll use day to day.
"""

from __future__ import annotations

import subprocess
from pathlib import Path


def _hms_to_seconds(t: str) -> float:
    parts = [float(p) for p in str(t).strip().split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return h * 3600 + m * 60 + s


def export_clip(video_mp4: str | Path, start: str, end: str, out_path: str | Path,
                pad: float = 0.0) -> Path:
    """
    Cut [start, end] (HH:MM:SS) from the VOD into a standalone mp4.
    `pad` adds a few seconds of handle on each side so editors have room to trim.
    """
    s = max(0.0, _hms_to_seconds(start) - pad)
    e = _hms_to_seconds(end) + pad
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    # Re-encode (not stream-copy) so the cut is frame-accurate at the requested points.
    cmd = [
        "ffmpeg", "-y", "-ss", f"{s:.3f}", "-to", f"{e:.3f}", "-i", str(video_mp4),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-c:a", "aac", "-movflags", "+faststart", str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg cut failed:\n{proc.stderr[-2000:]}")
    return out


def export_approved(video_mp4: str | Path, candidates: list[dict], out_dir: str | Path,
                    pad: float = 2.0) -> list[Path]:
    """Cut every candidate in the list (e.g. the approved ones) into out_dir."""
    out_dir = Path(out_dir)
    paths = []
    for i, c in enumerate(candidates, 1):
        safe = "".join(ch if ch.isalnum() or ch in " -_" else "" for ch in c.get("title", "clip"))[:60].strip()
        name = f"{i:02d}_{safe or 'clip'}.mp4"
        paths.append(export_clip(video_mp4, c["start"], c["end"], out_dir / name, pad=pad))
    return paths


def create_twitch_clip(broadcaster_id: str, user_token: str, client_id: str) -> dict:
    """
    Make a Twitch-hosted clip of the recent/live broadcast via Helix.
    Requires a user token with clips:edit from the broadcaster or a channel editor.
    Returns the API payload (includes the clip id and an edit_url).
    """
    import requests

    r = requests.post(
        "https://api.twitch.tv/helix/clips",
        params={"broadcaster_id": broadcaster_id},
        headers={"Authorization": f"Bearer {user_token}", "Client-Id": client_id},
        timeout=30,
    )
    r.raise_for_status()
    return r.json()
