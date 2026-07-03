"""
Signal timeline.

Turns raw chat AND audio loudness into per-second numbers, then attaches a compact
reaction read-out to each transcript segment so the detector model can *see* where the
audience reacted and where the streamer got loud, relative to what was said.

Chat is the strongest cheap signal: a spike means real humans reacted in real time.
Audio loudness is a useful secondary cue (the streamer shouted / laughed), but a great
clip can be completely quiet, so audio is never required.

Note on resolution: Twitch VOD chat downloads at whole-second resolution since a 2022
API change — fine here, we bucket per second anyway.
"""

from __future__ import annotations

import json
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np


# ----------------------------- chat -----------------------------

@dataclass
class ChatMessage:
    offset: float   # seconds from VOD start
    user: str
    body: str


def load_chat(path: str | Path) -> list[ChatMessage]:
    """
    Parse a TwitchDownloader chat JSON export.

    Expected shape (TwitchDownloaderCLI `chatdownload -E`):
      {"comments": [
          {"content_offset_seconds": 12.3,
           "commenter": {"display_name": "user"},
           "message": {"body": "POG"}},
          ...
      ]}
    """
    data = json.loads(Path(path).read_text())
    out: list[ChatMessage] = []
    for c in data.get("comments", []):
        try:
            offset = float(c["content_offset_seconds"])
            user = c.get("commenter", {}).get("display_name", "?")
            body = c.get("message", {}).get("body", "")
        except (KeyError, TypeError, ValueError):
            continue
        out.append(ChatMessage(offset=offset, user=user, body=body))
    out.sort(key=lambda m: m.offset)
    return out


def chat_rate_per_second(messages: list[ChatMessage], duration: float) -> list[float]:
    """messages-per-second array, one bucket per whole second of the VOD."""
    n = int(duration) + 1
    counts = [0.0] * n
    for m in messages:
        i = int(m.offset)
        if 0 <= i < n:
            counts[i] += 1
    return counts


# ----------------------------- audio -----------------------------

def load_loudness(wav_path: str | Path) -> list[float]:
    """
    Per-second loudness (RMS) from a mono PCM WAV, normalized to 0..1.

    In production, ingest.py decodes the VOD audio to a 16 kHz mono 16-bit WAV with
    ffmpeg first; this reads that. Returns one value per whole second.
    """
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        n_frames = w.getnframes()
        channels = w.getnchannels()
        raw = w.readframes(n_frames)

    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    samples /= 32768.0  # to -1..1

    seconds = int(np.ceil(len(samples) / sr))
    rms = np.zeros(seconds, dtype=np.float32)
    for s in range(seconds):
        chunk = samples[s * sr : (s + 1) * sr]
        if len(chunk):
            rms[s] = float(np.sqrt(np.mean(chunk ** 2)))
    peak = rms.max() if rms.size and rms.max() > 0 else 1.0
    return (rms / peak).tolist()


# ----------------------------- shared intensity -----------------------------

def _baseline(values: list[float]) -> float:
    """A robust 'normal' level — the median of non-zero buckets (so dead air doesn't
    drag the baseline to zero)."""
    nonzero = sorted(v for v in values if v > 0)
    if not nonzero:
        return 0.0
    return nonzero[len(nonzero) // 2]


# Five intensity levels rendered as a tiny inline bar.
_BARS = "▁▃▅▇█"


def _intensity(value: float, baseline: float) -> int:
    if baseline <= 0:
        return 0
    ratio = value / baseline
    if ratio < 1.2:
        return 0
    if ratio < 2:
        return 1
    if ratio < 3.5:
        return 2
    if ratio < 6:
        return 3
    return 4


def baselines_for(
    messages: list[ChatMessage],
    duration: float,
    loudness: list[float] | None = None,
) -> dict:
    """Precompute the per-second arrays and baselines used during annotation."""
    counts = chat_rate_per_second(messages, duration)
    ctx = {
        "counts": counts,
        "chat_baseline": _baseline(counts),
        "loudness": loudness or [],
        "audio_baseline": _baseline(loudness) if loudness else 0.0,
    }
    return ctx


# ----------------------------- per-segment annotation -----------------------------

@dataclass
class SegmentSignals:
    chat_bar: str
    chat_rate: float
    chat_spike: bool
    audio_bar: str          # "" if no audio loaded
    audio_spike: bool
    sample_msgs: list


def annotate_segment(start: float, end: float, messages: list[ChatMessage], ctx: dict) -> SegmentSignals:
    """Summarize chat + audio reaction across one transcript segment's time span."""
    lo, hi = int(start), int(end) + 1
    counts = ctx["counts"]
    window = counts[lo:hi] if lo < len(counts) else [0.0]
    peak_rate = max(window) if window else 0.0
    chat_level = _intensity(peak_rate, ctx["chat_baseline"])
    chat_spike = chat_level >= 3

    # audio
    audio_bar, audio_spike = "", False
    loud = ctx.get("loudness") or []
    if loud:
        a_window = loud[lo:hi] if lo < len(loud) else [0.0]
        a_peak = max(a_window) if a_window else 0.0
        a_level = _intensity(a_peak, ctx["audio_baseline"])
        audio_bar = _BARS[a_level]
        audio_spike = a_level >= 3

    sample = []
    if chat_spike:
        hot = lo + (window.index(peak_rate) if peak_rate in window else 0)
        for m in messages:
            if hot <= m.offset < hot + 1:
                sample.append(f"{m.user}: {m.body}")
            if len(sample) >= 4:
                break

    return SegmentSignals(
        chat_bar=_BARS[chat_level],
        chat_rate=peak_rate,
        chat_spike=chat_spike,
        audio_bar=audio_bar,
        audio_spike=audio_spike,
        sample_msgs=sample,
    )
