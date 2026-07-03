"""
Detector — the pipeline that ties it together.

  transcript + chat  ->  overlapping windows  ->  annotated text  ->  Claude  ->  candidates  ->  dedup

Two-pass cost control: a cheap model (Haiku) does a first sweep to drop windows that
are obviously dead air, then the strong model (Sonnet) only scores the survivors.
On a 6-hour VOD that typically cuts detection spend by an order of magnitude.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from profile import StreamerProfile
from prompt import build_system_prompt, build_user_message
from signals import (
    ChatMessage,
    load_chat,
    load_loudness,
    baselines_for,
    annotate_segment,
)

# Models (see Anthropic docs for the current roster). Override via env if you like.
MODEL_DETECT = os.environ.get("CLIP_MODEL_DETECT", "claude-sonnet-4-6")
MODEL_PREFILTER = os.environ.get("CLIP_MODEL_PREFILTER", "claude-haiku-4-5-20251001")


# ----------------------------- transcript -----------------------------

@dataclass
class Segment:
    start: float
    end: float
    text: str


def load_transcript(path: str | Path) -> list[Segment]:
    """
    Load a Whisper-style transcript JSON:
      {"segments": [{"start": 0.0, "end": 4.2, "text": "..."}, ...]}
    AssemblyAI output maps cleanly onto the same shape.
    """
    data = json.loads(Path(path).read_text())
    segs = [
        Segment(float(s["start"]), float(s["end"]), s["text"].strip())
        for s in data.get("segments", [])
    ]
    segs.sort(key=lambda s: s.start)
    return segs


def hms(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


# ----------------------------- windowing -----------------------------

def make_windows(
    segments: list[Segment],
    window_sec: float = 600.0,   # 10-minute windows
    overlap_sec: float = 60.0,   # 1-minute overlap so moments aren't severed at a seam
) -> list[tuple[float, float, list[Segment]]]:
    if not segments:
        return []
    end_time = segments[-1].end
    windows = []
    start = 0.0
    step = window_sec - overlap_sec
    while start < end_time:
        stop = start + window_sec
        chunk = [s for s in segments if s.start < stop and s.end > start]
        if chunk:
            windows.append((start, stop, chunk))
        start += step
    return windows


def render_window(chunk: list[Segment], messages: list[ChatMessage], ctx: dict) -> str:
    """Build the annotated transcript text the model reads."""
    has_audio = bool(ctx.get("loudness"))
    lines = []
    for seg in chunk:
        sig = annotate_segment(seg.start, seg.end, messages, ctx)
        meters = f"chat:{sig.chat_bar}"
        if has_audio:
            meters += f" vol:{sig.audio_bar}"
        line = f"[{hms(seg.start)} → {hms(seg.end)}] {meters} {seg.text}"
        if sig.chat_spike and sig.sample_msgs:
            joined = " | ".join(sig.sample_msgs)
            line += f"   (chat ~{int(sig.chat_rate)}/s: {joined})"
        lines.append(line)
    return "\n".join(lines)


# ----------------------------- the API call -----------------------------

def _call_claude(system: str, user: str, model: str, max_tokens: int = 2000) -> str:
    """Single Messages API call. Requires ANTHROPIC_API_KEY in the environment."""
    import anthropic  # imported here so --dry-run works without the package/key

    client = anthropic.Anthropic()
    resp = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
    )
    return "".join(block.text for block in resp.content if block.type == "text")


def _parse_candidates(raw: str) -> list[dict]:
    """Pull the JSON array out of the model response, defensively."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1].lstrip("json").strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        # last-ditch: grab the outermost [...] block
        i, j = raw.find("["), raw.rfind("]")
        if 0 <= i < j:
            try:
                return json.loads(raw[i : j + 1])
            except json.JSONDecodeError:
                return []
        return []


def _prefilter_worth_scoring(window_text: str) -> bool:
    """Cheap yes/no: is there anything in this window worth the strong model's time?"""
    system = (
        "You are a fast triage filter for a clip-detection pipeline. Given a stream "
        "transcript window annotated with live-chat reaction bars, answer with a single "
        "word: YES if it plausibly contains at least one clipable moment (a chat spike, "
        "a clear emotional beat, a funny or high-skill moment), or NO if it is filler, "
        "dead air, or routine talk. When unsure, answer YES."
    )
    out = _call_claude(system, window_text, MODEL_PREFILTER, max_tokens=5)
    return "NO" not in out.upper()


# ----------------------------- dedup across seams -----------------------------

def _to_seconds(t: str) -> float:
    parts = [int(p) for p in str(t).split(":")]
    while len(parts) < 3:
        parts.insert(0, 0)
    h, m, s = parts[-3:]
    return h * 3600 + m * 60 + s


def dedup(candidates: list[dict]) -> list[dict]:
    """Merge candidates whose time spans overlap (same moment caught in two windows).
    Keep the higher-confidence version."""
    if not candidates:
        return []
    enriched = []
    for c in candidates:
        try:
            enriched.append((_to_seconds(c["start"]), _to_seconds(c["end"]), c))
        except (KeyError, ValueError):
            continue
    enriched.sort(key=lambda x: x[0])

    merged: list[tuple[float, float, dict]] = []
    for s, e, c in enriched:
        if merged and s <= merged[-1][1]:  # overlaps the previous kept span
            ps, pe, pc = merged[-1]
            if c.get("confidence", 0) > pc.get("confidence", 0):
                merged[-1] = (min(ps, s), max(pe, e), c)
            else:
                merged[-1] = (min(ps, s), max(pe, e), pc)
        else:
            merged.append((s, e, c))
    return [c for _, _, c in merged]


# ----------------------------- top-level run -----------------------------

def detect(
    transcript_path: str | Path,
    chat_path: str | Path,
    profile: StreamerProfile,
    audio_path: str | Path | None = None,
    use_prefilter: bool = True,
    dry_run: bool = False,
) -> list[dict]:
    """
    Run detection over a whole VOD.
    audio_path: optional mono WAV of the VOD audio; when given, a loudness meter is
      added to each line so the model can see where the streamer got loud.
    dry_run=True skips all API calls and instead returns the rendered prompts, so you
    can inspect exactly what the model would see without spending a token.
    """
    segments = load_transcript(transcript_path)
    messages = load_chat(chat_path)
    duration = segments[-1].end if segments else 0.0
    loudness = load_loudness(audio_path) if audio_path else None
    ctx = baselines_for(messages, duration, loudness)

    system = build_system_prompt(profile)
    windows = make_windows(segments)

    if dry_run:
        previews = []
        for w_start, w_stop, chunk in windows:
            text = render_window(chunk, messages, ctx)
            previews.append(
                {
                    "window": f"{hms(w_start)}–{hms(w_stop)}",
                    "system_prompt": system,
                    "user_message": build_user_message(text, hms(w_start), hms(w_stop)),
                }
            )
        return previews

    all_candidates: list[dict] = []
    for w_start, w_stop, chunk in windows:
        text = render_window(chunk, messages, ctx)
        if use_prefilter and not _prefilter_worth_scoring(text):
            continue
        user = build_user_message(text, hms(w_start), hms(w_stop))
        raw = _call_claude(system, user, MODEL_DETECT)
        all_candidates.extend(_parse_candidates(raw))

    return dedup(all_candidates)
