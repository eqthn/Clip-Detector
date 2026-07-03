"""
Analytics ingestion (closes the loop).

Once a clip is published, its real performance (views, retention, shares) gets written
back onto the candidate in Notion. That turns the whole system into a feedback machine:
a clip the model scored 0.6 that hit 500k views is a specific lesson.

Reality check on platform APIs:
  - YouTube: Data API v3 gives public view counts by video ID (key below). Watch-time
    retention needs the YouTube Analytics API with channel OAuth — out of scope for a
    rough draft, so retention comes in via the CSV path for now.
  - TikTok / Instagram: analytics are gated behind business/creator API approval. The
    dependable path today is the CSV export from each platform's studio.

So the workhorse is `update_from_csv` — it works for every platform on day one. The
YouTube fetcher is a convenience on top.
"""

from __future__ import annotations

import csv
from pathlib import Path


def update_from_csv(bridge, csv_path: str | Path) -> int:
    """
    Read a CSV of published-clip metrics and write them back to Notion.
    Columns (header row): clip_page_id, views, retention, shares, published_url
      - retention is 0..1 (e.g. 0.62 for 62%); blank cells are skipped.
    Returns the number of rows updated.
    """
    n = 0
    with open(csv_path, newline="") as f:
        for row in csv.DictReader(f):
            pid = (row.get("clip_page_id") or "").strip()
            if not pid:
                continue
            bridge.update_performance(
                pid,
                views=_num(row.get("views")),
                retention=_num(row.get("retention")),
                shares=_num(row.get("shares")),
                published_url=(row.get("published_url") or "").strip() or None,
            )
            n += 1
    return n


def fetch_youtube_views(video_id: str, api_key: str) -> int | None:
    """Public view count for a YouTube video via Data API v3 (no OAuth needed)."""
    import requests

    r = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={"part": "statistics", "id": video_id, "key": api_key},
        timeout=30,
    )
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return None
    return int(items[0]["statistics"].get("viewCount", 0))


def sync_performance(bridge, entries: list[dict]) -> int:
    """
    Generic programmatic path. entries: list of dicts with at least clip_page_id, plus
    any of views / retention / shares / published_url. Returns count updated.
    """
    for e in entries:
        bridge.update_performance(
            e["clip_page_id"],
            views=e.get("views"),
            retention=e.get("retention"),
            shares=e.get("shares"),
            published_url=e.get("published_url"),
        )
    return len(entries)


def _num(v):
    if v is None or str(v).strip() == "":
        return None
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None
