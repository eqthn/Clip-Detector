"""
Transcription (stage 2).

Turns the VOD audio into a timestamped transcript in the shape the detector expects:
  {"segments": [{"start": float, "end": float, "text": str}, ...]}

Two backends:
  - whisper     : local, free, great for dev. Uses faster-whisper.
                  pip install faster-whisper
  - assemblyai  : hosted, better diarization/word-timestamps, paid. Set ASSEMBLYAI_API_KEY.

Pick whisper while building; switch to assemblyai for production volume.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path


def transcribe_whisper(wav_path: str | Path, model_size: str = "base") -> dict:
    """Local transcription with faster-whisper. model_size: tiny|base|small|medium|large-v3."""
    from faster_whisper import WhisperModel  # imported lazily so the module loads without it

    model = WhisperModel(model_size, compute_type="int8")
    segments, _info = model.transcribe(str(wav_path), vad_filter=True)
    out = [{"start": float(s.start), "end": float(s.end), "text": s.text.strip()} for s in segments]
    return {"segments": out}


def transcribe_assemblyai(audio_path: str | Path, api_key: str | None = None) -> dict:
    """Hosted transcription via AssemblyAI. Uploads the file, polls until done."""
    import requests

    key = api_key or os.environ.get("ASSEMBLYAI_API_KEY", "")
    if not key:
        raise RuntimeError("Set ASSEMBLYAI_API_KEY to use the assemblyai backend.")
    base = "https://api.assemblyai.com/v2"
    headers = {"authorization": key}

    with open(audio_path, "rb") as f:
        up = requests.post(f"{base}/upload", headers=headers, data=f, timeout=600)
    up.raise_for_status()
    audio_url = up.json()["upload_url"]

    job = requests.post(f"{base}/transcript", headers=headers,
                        json={"audio_url": audio_url, "punctuate": True}, timeout=60)
    job.raise_for_status()
    tid = job.json()["id"]

    while True:
        r = requests.get(f"{base}/transcript/{tid}", headers=headers, timeout=60)
        r.raise_for_status()
        data = r.json()
        if data["status"] == "completed":
            break
        if data["status"] == "error":
            raise RuntimeError(f"AssemblyAI error: {data.get('error')}")
        time.sleep(5)

    # Build ~sentence segments from word timings.
    segs = []
    for s in data.get("sentences", []) or []:
        segs.append({"start": s["start"] / 1000.0, "end": s["end"] / 1000.0, "text": s["text"]})
    if not segs:  # fallback: one big segment
        segs = [{"start": 0.0, "end": (data.get("audio_duration") or 0), "text": data.get("text", "")}]
    return {"segments": segs}


def transcribe(audio_path: str | Path, backend: str = "whisper",
               out_path: str | Path | None = None, **kw) -> Path:
    """Transcribe and write the transcript JSON. Returns the output path."""
    if backend == "whisper":
        result = transcribe_whisper(audio_path, **kw)
    elif backend == "assemblyai":
        result = transcribe_assemblyai(audio_path, **kw)
    else:
        raise ValueError(f"unknown backend: {backend}")

    out = Path(out_path) if out_path else Path(audio_path).with_suffix(".transcript.json")
    out.write_text(json.dumps(result, indent=2))
    return out
