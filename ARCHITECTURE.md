# Architecture

The system takes a Twitch VOD and ends with reviewed, exportable short-form clips,
getting more tailored to each streamer over time. Six stages plus a learning loop.

```
   ┌────────────┐   ┌────────────┐   ┌────────────┐   ┌────────────┐
   │ 1 INGEST   │──▶│ 2 TRANSCRIBE│──▶│ 3 DETECT   │──▶│ 4 REVIEW   │
   │ vod + chat │   │ audio→text │   │ find clips │   │ editor queue│
   └────────────┘   └────────────┘   └────────────┘   └─────┬──────┘
        ingest.py      transcribe.py    detector.py         │ review_app/
        clip_export.py                  prompt.py           │
                                        signals.py          ▼
   ┌────────────┐   ┌────────────┐                    ┌────────────┐
   │ 6 LEARN    │◀──│ 5 ANALYTICS│◀───────────────────│  EXPORT    │
   │ tune weights│  │ perf → Notion│                   │ cut clips  │
   └─────┬──────┘   └────────────┘                    └────────────┘
         │ learning.py   analytics.py                   clip_export.py
         └──▶ updates each streamer's profile (signal weights)
```

Notion is the shared state across stages — the four databases (Creator Profiles,
Reference Creators / Style DNA, Clip Candidates, Editor Feedback) hold the records,
and `notion_bridge.py` is the only thing that talks to them.

## Stage by stage

1. **Ingest** (`ingest.py`) — TwitchDownloaderCLI pulls the VOD video + chat replay;
   ffmpeg extracts a 16 kHz mono WAV. VODs expire (7–60 days), so run this on a timer.
2. **Transcribe** (`transcribe.py`) — Whisper (local, dev) or AssemblyAI (hosted, prod)
   turns the WAV into `{"segments":[{start,end,text}]}`.
3. **Detect** (`detector.py` + `prompt.py` + `signals.py`) — the core IP. Chat and audio
   loudness become per-second reaction meters attached to each transcript line; the
   transcript is windowed (10 min, 1 min overlap); a cheap model triages, the strong
   model scores survivors; overlapping hits are de-duplicated. Output: scored candidates
   with justifications and editing briefs, weighted by the streamer's profile.
4. **Review** (`review_app/`) — a keyboard-driven queue where editors approve / reject /
   re-trim. Every decision updates the candidate's status and logs a feedback record.
5. **Analytics** (`analytics.py`) — once clips publish, views / retention / shares are
   written back onto the candidate, so the system sees what actually performed.
6. **Learn** (`learning.py`) — reads the feedback (and, via analytics, real performance)
   and nudges each streamer's signal weights, so detection sharpens per creator.

Plus **export** (`clip_export.py`) — cuts approved candidates from the downloaded VOD
into editable mp4s (the dependable ffmpeg path), with an optional Twitch Helix clip call.

## The two things that make it "tailored"

- **`StreamerProfile`** (`profile.py`) — per-creator niche, persona, few-shot bangers,
  avoid-list, and **signal weights**. Feeds the detection prompt.
- **The learning loop** — editor feedback moves those weights over time. This is why the
  20th review session produces better candidates than the 1st.

## Orchestration

- `pipeline.py` runs stages 1–4 for one VOD in a single command (with `--plan` to dry-run).
- `run.py` runs just detection against files you already have (with `--dry-run` to inspect
  the exact prompt, and `--sync-notion` to push results).

## What's stubbed / rough-draft caveats

- Transcription and ingestion call external tools (TwitchDownloaderCLI, ffmpeg, Whisper)
  that must be installed; they're wrapped but not exercised in the sample run.
- TikTok/Instagram analytics come in via CSV (their APIs are gated); YouTube view counts
  have a direct fetcher.
- The review app links the Twitch player when a candidate carries a `vod_id`; wiring that
  field through detection is a small follow-up.
