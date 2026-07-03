"""
End-to-end pipeline.

One command takes a VOD from URL to reviewed-ready candidates in Notion:

    ingest (audio + chat)  ->  transcribe  ->  detect  ->  sync to Notion

Usage:
    python pipeline.py https://www.twitch.tv/videos/123456789 sample/profile.json
    python pipeline.py <vod_url> <profile.json> --plan      # show the steps, run nothing
    python pipeline.py <vod_url> <profile.json> --no-sync   # detect but don't push

Run this on a timer after each stream — Twitch VODs expire, so don't let them sit.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from profile import StreamerProfile


def process_vod(
    vod_url: str,
    profile_path: str,
    *,
    transcribe_backend: str = "whisper",
    sync: bool = True,
    work_dir: str = "vods",
    plan_only: bool = False,
) -> dict:
    profile = StreamerProfile.from_json(profile_path)

    steps = [
        f"1. Ingest VOD audio + chat     -> {work_dir}/<id>.wav, <id>_chat.json",
        f"2. Transcribe ({transcribe_backend})        -> <id>.transcript.json",
        f"3. Detect clipable moments     -> candidates (model scores each window)",
        f"4. {'Sync to Notion' if sync else 'Skip sync'}              -> Clip Candidates (Pending review)",
    ]
    if plan_only:
        print(f"Plan for {vod_url} (creator: {profile.name}):")
        for s in steps:
            print("   " + s)
        print("\n[plan only] nothing was run.")
        return {"plan": steps}

    # Imports deferred so --plan works without the heavy / external deps installed.
    from ingest import ingest
    from transcribe import transcribe
    from detector import detect

    print(f"[1/4] ingesting {vod_url} ...")
    ing = ingest(vod_url, out_dir=work_dir)

    print(f"[2/4] transcribing with {transcribe_backend} ...")
    transcript_path = transcribe(ing.audio_wav, backend=transcribe_backend,
                                 out_path=Path(work_dir) / f"{ing.vod_id}.transcript.json")

    print("[3/4] detecting moments ...")
    candidates = detect(transcript_path, ing.chat_json, profile, audio_path=ing.audio_wav)
    print(f"      {len(candidates)} candidate(s) found.")

    if sync and candidates:
        from notion_bridge import NotionBridge
        print("[4/4] syncing to Notion ...")
        bridge = NotionBridge()
        creator_id = profile.notion_page_id or bridge.find_creator(profile.name)
        if not creator_id:
            print(f"      WARNING: creator '{profile.name}' not found in Notion; skipping sync.")
        else:
            bridge.push_candidates(candidates, creator_id)
            print(f"      synced {len(candidates)} candidate(s) as Pending review.")
    elif sync:
        print("[4/4] nothing to sync.")

    out = Path(work_dir) / f"{ing.vod_id}.candidates.json"
    out.write_text(json.dumps(candidates, indent=2))
    return {"vod_id": ing.vod_id, "candidates": candidates, "candidates_path": str(out)}


def main() -> int:
    ap = argparse.ArgumentParser(description="Run the full VOD-to-Notion pipeline.")
    ap.add_argument("vod_url", help="Twitch VOD URL or numeric ID")
    ap.add_argument("profile", help="streamer profile JSON")
    ap.add_argument("--backend", default="whisper", choices=["whisper", "assemblyai"])
    ap.add_argument("--no-sync", action="store_true", help="detect but don't push to Notion")
    ap.add_argument("--plan", action="store_true", help="print the steps and run nothing")
    ap.add_argument("--work-dir", default="vods")
    args = ap.parse_args()

    process_vod(
        args.vod_url, args.profile,
        transcribe_backend=args.backend,
        sync=not args.no_sync,
        work_dir=args.work_dir,
        plan_only=args.plan,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
