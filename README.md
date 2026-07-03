# Clip Detector — tailored short-form clipping system

Finds clipable, potentially-viral moments in a Twitch streamer's VODs, attaches a
justification + editing brief to each, routes them through an editor review queue, and
gets more tailored to each streamer over time. Built for a short-form editing agency.

See `ARCHITECTURE.md` for the full system map. Quick version: six stages
(ingest → transcribe → detect → review → analytics → learn), with Notion as shared state.

## Try it in two minutes (no keys, no setup)

```bash
pip install -r requirements.txt

# 1) See what the detector feeds the model, on a synthetic sample stream:
python run.py --sample --dry-run

# 2) Try the editor review queue (runs in demo mode without a Notion token):
cd review_app && python server.py        # open http://localhost:8000
```

The sample is a synthetic 12-minute Valorant session with three planted moments (a 1v3
clutch, a deadpan teammate-griefing bit, a heartfelt donation) buried in filler. In the
dry run you'll see chat **and** voice reaction meters (`▁▃▅▇█`) light up at the right
spots. In the review app you swipe through candidates with the keyboard (A approve,
R reject, T re-trim, U undo).

## Real detection

```bash
export ANTHROPIC_API_KEY=sk-ant-...
python run.py --sample                                  # detect on the sample
python run.py --sample --sync-notion                    # detect + push to Notion
python run.py --transcript t.json --chat c.json \
              --audio a.wav --profile p.json --out out.json
```

## Full pipeline, one VOD at a time

```bash
python pipeline.py https://www.twitch.tv/videos/<id> sample/profile.json
python pipeline.py <vod_url> <profile.json> --plan      # show steps, run nothing
```

This ingests, transcribes, detects, and syncs in one go. Run it on a timer after each
stream — **Twitch VODs expire (7 days regular, 14 affiliate, 60 partner/Prime), then
they're deleted.** A missed VOD is gone.

## One-time setup for production

External tools (not pip):
- **TwitchDownloaderCLI** — https://github.com/lay295/TwitchDownloader (VOD + chat)
- **ffmpeg** — audio extraction + clip cutting

Transcription: `pip install faster-whisper` for local, or set `ASSEMBLYAI_API_KEY` for hosted.

Notion: create an internal integration at https://www.notion.so/my-integrations, then open
each of the four databases → Connections → add it. `export NOTION_TOKEN=ntn_xxx`.
The data-source IDs are baked into `notion_bridge.py` (`DATA_SOURCES`).

## The files

| File | Stage | What it does |
|------|-------|--------------|
| `ingest.py` | 1 | download VOD video + chat, extract audio WAV |
| `transcribe.py` | 2 | Whisper / AssemblyAI → transcript JSON |
| `signals.py` | 3 | chat + audio loudness → per-second reaction meters |
| `prompt.py` | 3 | **the detection prompt — the content eye. Iterate here most.** |
| `detector.py` | 3 | windowing, two-pass scoring, seam dedup |
| `profile.py` | 3 | **per-streamer profile + signal weights (what makes it tailored)** |
| `review_app/` | 4 | editor review queue (FastAPI + keyboard-driven UI) |
| `analytics.py` | 5 | published performance → Notion |
| `learning.py` | 6 | **editor feedback → adjusted signal weights** |
| `clip_export.py` | — | cut approved candidates from the VOD into editable mp4s |
| `notion_bridge.py` | all | the only thing that talks to Notion |
| `pipeline.py` | 1–4 | end-to-end orchestration for one VOD |
| `run.py` | 3 | detection CLI |

## How it improves over time

1. Editors review candidates; decisions log to the Editor Feedback database.
2. `learning.py` reads that feedback, attributes it to the signals that fired, and nudges
   the streamer's signal weights (clutch plays approved → weight up; "unexpected" rejected
   → weight down).
3. Published-clip analytics feed the same loop with real performance.

The 20th review session produces better candidates than the 1st, per streamer.

## Cost control

Detection runs a cheap **Haiku** triage pass to drop dead-air windows, then spends the
stronger **Sonnet** model only on survivors. Disable with `--no-prefilter`. Override models
via `CLIP_MODEL_DETECT` / `CLIP_MODEL_PREFILTER`.

## Rough-draft caveats

- Ingestion/transcription wrap external tools that must be installed; the sample run
  doesn't exercise them.
- TikTok/IG analytics come via CSV (gated APIs); YouTube view counts have a fetcher.
- The review player embeds when a candidate has a `vod_id` — wiring that through detection
  is a small follow-up.
