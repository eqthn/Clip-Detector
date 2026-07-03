"""
Run the clip detector.

  # See exactly what the model receives, no API key / no spend:
  python run.py --sample --dry-run

  # Real detection on the sample (needs ANTHROPIC_API_KEY):
  python run.py --sample

  # Real detection on your own files:
  python run.py --transcript path/to/transcript.json \
                --chat path/to/chat.json \
                --profile path/to/profile.json \
                --out candidates.json
"""

from __future__ import annotations

import argparse
import json
import sys

from profile import StreamerProfile
from detector import detect


def main() -> int:
    ap = argparse.ArgumentParser(description="Detect clipable moments in a VOD.")
    ap.add_argument("--sample", action="store_true", help="use the bundled sample data")
    ap.add_argument("--transcript", help="Whisper/AssemblyAI transcript JSON")
    ap.add_argument("--chat", help="TwitchDownloader chat JSON")
    ap.add_argument("--audio", help="mono WAV of the VOD audio (adds a loudness meter)")
    ap.add_argument("--profile", help="streamer profile JSON")
    ap.add_argument("--out", help="write candidates JSON here (default: stdout)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the prompts the model would see; make no API calls")
    ap.add_argument("--no-prefilter", action="store_true",
                    help="skip the cheap Haiku triage pass")
    ap.add_argument("--sync-notion", action="store_true",
                    help="after detection, push candidates into the Clip Candidates DB")
    ap.add_argument("--notion-dry-run", action="store_true",
                    help="with --sync-notion, build the Notion payloads but don't send them")
    args = ap.parse_args()

    if args.sample:
        transcript, chat, profile_path = (
            "sample/transcript.json", "sample/chat.json", "sample/profile.json")
        audio = "sample/audio.wav"
    else:
        if not (args.transcript and args.chat and args.profile):
            ap.error("provide --sample, or all of --transcript --chat --profile")
        transcript, chat, profile_path = args.transcript, args.chat, args.profile
        audio = args.audio

    profile = StreamerProfile.from_json(profile_path)

    result = detect(
        transcript, chat, profile,
        audio_path=audio,
        use_prefilter=not args.no_prefilter,
        dry_run=args.dry_run,
    )

    if args.dry_run:
        for i, p in enumerate(result, 1):
            print(f"\n{'='*70}\nWINDOW {i}: {p['window']}\n{'='*70}")
            if i == 1:
                print("\n--- SYSTEM PROMPT ---\n")
                print(p["system_prompt"])
            print("\n--- USER MESSAGE ---\n")
            print(p["user_message"])
        print(f"\n[dry run] {len(result)} window(s). No API calls made.")
        return 0

    payload = json.dumps(result, indent=2)
    if args.out:
        with open(args.out, "w") as f:
            f.write(payload)
        print(f"Wrote {len(result)} candidate(s) to {args.out}")
    else:
        print(payload)

    if args.sync_notion:
        _sync_to_notion(result, profile, dry=args.notion_dry_run)
    return 0


def _sync_to_notion(candidates, profile, dry=False):
    from notion_bridge import NotionBridge

    if not candidates:
        print("Nothing to sync.")
        return
    bridge = NotionBridge(dry_run=dry)
    creator_id = profile.notion_page_id or (None if dry else bridge.find_creator(profile.name))
    if not creator_id and not dry:
        print(f"Could not find creator '{profile.name}' in Notion. "
              f"Set notion_page_id in the profile, or create the creator row first.")
        return
    results = bridge.push_candidates(candidates, creator_id or "DRY_RUN_CREATOR_ID")
    if dry:
        print(f"\n[notion dry run] would create {len(results)} page(s). First payload:")
        print(json.dumps(results[0]["body"], indent=2))
    else:
        print(f"Synced {len(results)} candidate(s) to Notion (Pending review).")


if __name__ == "__main__":
    sys.exit(main())
