"""
Notion bridge.

Connects the detector's output to your Notion workspace:
  - push_candidates(): write detected clips into the "Clip Candidates" database as
    "Pending review" rows, each linked to its creator.
  - pull_pending(): read candidates awaiting review (the feed for the review queue).
  - set_review() + log_feedback(): record an editor's decision (stage 6).

This talks to the official Notion REST API with YOUR integration token — it does not
use any chat-assistant connection. Set it up once:

  1. Create an internal integration at https://www.notion.so/my-integrations
  2. Open each of the four databases → Connections → add your integration
  3. export NOTION_TOKEN=ntn_xxx

We pin Notion-Version 2025-09-03 and use data_source_id parents, which is the format
Notion's own upgrade guide recommends and which works across API versions.
"""

from __future__ import annotations

import os
import requests

NOTION_API = "https://api.notion.com/v1"
NOTION_VERSION = "2025-09-03"

# Data source IDs for this agency's workspace (from the four databases we built).
# If you rebuild the databases, update these.
DATA_SOURCES = {
    "creator_profiles": "81e7642f-1fff-471f-9e59-1202d77c731d",
    "reference_creators": "8dfb225f-7b8b-4445-b66d-69d108ebc1f1",
    "clip_candidates": "fd1a709c-ed0f-4185-bafd-fcf37ed330e5",
    "editor_feedback": "ae98fa75-3809-40c4-8cc2-d06df2145c75",
}

# Detector signal names (snake_case) -> "Signals That Fired" option labels in Notion.
SIGNAL_LABELS = {
    "emotional_spike": "Emotional spike",
    "narrative_peak": "Narrative peak",
    "chat_velocity": "Chat velocity",
    "audio_spike": "Audio spike",
    "clutch_play": "Clutch play",
    "funny_moment": "Funny moment",
    "unexpected": "Unexpected",
}


def _rt(text: str) -> dict:
    """rich_text / title value helper (Notion truncates single text nodes at 2000 chars)."""
    return [{"text": {"content": (text or "")[:2000]}}]


def candidate_to_properties(
    candidate: dict,
    creator_page_id: str,
    reference_page_id: str | None = None,
) -> dict:
    """Map one detector candidate onto Clip Candidates database properties."""
    signals = [
        {"name": SIGNAL_LABELS[s]}
        for s in candidate.get("signals", [])
        if s in SIGNAL_LABELS
    ]
    hook = candidate.get("hook_note", "")
    caption = candidate.get("caption_idea", "")
    brief = f"Hook: {hook}\nCaption: {caption}".strip()
    length = candidate.get("suggested_length_sec")
    start, end = candidate.get("start", "?"), candidate.get("end", "?")

    props: dict = {
        "Clip Title": {"title": _rt(candidate.get("title", "Untitled clip"))},
        "Creator": {"relation": [{"id": creator_page_id}]},
        "VOD Timestamp": {"rich_text": _rt(f"{start} \u2192 {end}")},
        # Notion's percent format shows the stored value \u00d7100, so 0.88 -> "88%".
        "AI Confidence": {"number": float(candidate.get("confidence", 0) or 0)},
        "Signals That Fired": {"multi_select": signals},
        "AI Justification": {"rich_text": _rt(candidate.get("justification", ""))},
        "Editing Brief": {"rich_text": _rt(brief)},
        "Review Status": {"select": {"name": "Pending review"}},
    }
    if length is not None:
        props["Target Length"] = {"rich_text": _rt(f"{length}s")}
    if reference_page_id:
        props["Reference Pattern Used"] = {"relation": [{"id": reference_page_id}]}
    return props


class NotionBridge:
    def __init__(self, token: str | None = None, *, dry_run: bool = False):
        self.token = token or os.environ.get("NOTION_TOKEN", "")
        self.dry_run = dry_run
        if not self.token and not dry_run:
            raise RuntimeError("Set NOTION_TOKEN or pass token=... (or use dry_run=True).")

    # --- low-level ---
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        }

    def _post(self, path: str, body: dict) -> dict:
        r = requests.post(f"{NOTION_API}{path}", headers=self._headers(), json=body, timeout=30)
        r.raise_for_status()
        return r.json()

    def _get(self, path: str) -> dict:
        r = requests.get(f"{NOTION_API}{path}", headers=self._headers(), timeout=30)
        r.raise_for_status()
        return r.json()

    def _patch(self, path: str, body: dict) -> dict:
        r = requests.patch(f"{NOTION_API}{path}", headers=self._headers(), json=body, timeout=30)
        r.raise_for_status()
        return r.json()

    # --- writes ---
    def push_candidate(self, candidate, creator_page_id, reference_page_id=None) -> dict:
        body = {
            "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCES["clip_candidates"]},
            "properties": candidate_to_properties(candidate, creator_page_id, reference_page_id),
        }
        if self.dry_run:
            return {"dry_run": True, "body": body}
        return self._post("/pages", body)

    def push_candidates(self, candidates, creator_page_id, reference_page_id=None) -> list:
        results = []
        for c in candidates:
            results.append(self.push_candidate(c, creator_page_id, reference_page_id))
        return results

    # --- reads ---
    def find_creator(self, name: str) -> str | None:
        """Resolve a creator's page ID by exact title match in Creator Profiles."""
        if self.dry_run:
            return None
        body = {"filter": {"property": "Creator Name", "title": {"equals": name}}, "page_size": 1}
        data = self._post(f"/data_sources/{DATA_SOURCES['creator_profiles']}/query", body)
        results = data.get("results", [])
        return results[0]["id"] if results else None

    def pull_pending(self, creator_page_id: str | None = None) -> list[dict]:
        """Return candidates with Review Status = Pending review — the review queue feed."""
        if self.dry_run:
            return []
        flt = {"property": "Review Status", "select": {"equals": "Pending review"}}
        if creator_page_id:
            flt = {"and": [flt, {"property": "Creator", "relation": {"contains": creator_page_id}}]}
        body = {"filter": flt, "sorts": [{"property": "AI Confidence", "direction": "descending"}]}
        data = self._post(f"/data_sources/{DATA_SOURCES['clip_candidates']}/query", body)
        return [_simplify(p) for p in data.get("results", [])]

    # --- analytics + learning ---
    def update_performance(self, clip_page_id, views=None, retention=None, shares=None,
                           published_url=None, mark_published=True) -> dict:
        """Write published-clip metrics back onto a candidate (closes the analytics loop)."""
        props: dict = {}
        if views is not None:
            props["Published Views"] = {"number": int(views)}
        if retention is not None:
            props["Retention %"] = {"number": float(retention)}   # 0..1, shows ×100
        if shares is not None:
            props["Shares"] = {"number": int(shares)}
        if published_url:
            props["Published URL"] = {"url": published_url}
        if mark_published:
            props["Review Status"] = {"select": {"name": "Published"}}
        body = {"properties": props}
        if self.dry_run:
            return {"dry_run": True, "page_id": clip_page_id, "body": body}
        return self._patch(f"/pages/{clip_page_id}", body)

    def collect_feedback_events(self, creator_page_id: str | None = None) -> list[dict]:
        """
        Read Editor Feedback rows, follow each to its clip to learn which signals fired,
        and return events the learning loop can consume:
          {"signals": [...snake...], "decision": "...", "signal_correct": "..."}
        Optionally restrict to one creator.
        """
        if self.dry_run:
            return []
        inverse = {v: k for k, v in SIGNAL_LABELS.items()}
        data = self._post(f"/data_sources/{DATA_SOURCES['editor_feedback']}/query", {})
        events = []
        for row in data.get("results", []):
            p = row.get("properties", {})
            decision = (p.get("Decision", {}).get("select") or {}).get("name", "")
            correct = (p.get("Signal Was Correct?", {}).get("select") or {}).get("name", "")
            clip_rel = p.get("Clip", {}).get("relation", [])
            if not clip_rel:
                continue
            clip = self._get(f"/pages/{clip_rel[0]['id']}")
            cp = clip.get("properties", {})
            if creator_page_id:
                creators = [r["id"] for r in cp.get("Creator", {}).get("relation", [])]
                if creator_page_id not in creators:
                    continue
            sig_labels = [s["name"] for s in cp.get("Signals That Fired", {}).get("multi_select", [])]
            signals = [inverse[l] for l in sig_labels if l in inverse]
            events.append({"signals": signals, "decision": decision, "signal_correct": correct})
        return events

    # --- review actions (stage 6) ---
    def set_review(self, page_id: str, status: str) -> dict:
        """status in: Pending review, Approved, Rejected, Re-trim, Published."""
        body = {"properties": {"Review Status": {"select": {"name": status}}}}
        if self.dry_run:
            return {"dry_run": True, "page_id": page_id, "body": body}
        return self._patch(f"/pages/{page_id}", body)

    def log_feedback(self, clip_page_id, editor, decision, why="", signal_correct="Yes",
                     weight_change="") -> dict:
        """Write one labeled training example into the Editor Feedback database."""
        body = {
            "parent": {"type": "data_source_id", "data_source_id": DATA_SOURCES["editor_feedback"]},
            "properties": {
                "Feedback Entry": {"title": _rt(f"{decision} by {editor}")},
                "Clip": {"relation": [{"id": clip_page_id}]},
                "Editor": {"select": {"name": editor}},
                "Decision": {"select": {"name": decision}},
                "Why Good / Bad": {"rich_text": _rt(why)},
                "Signal Was Correct?": {"select": {"name": signal_correct}},
                "Suggested Weight Change": {"rich_text": _rt(weight_change)},
            },
        }
        if self.dry_run:
            return {"dry_run": True, "body": body}
        return self._post("/pages", body)


def _simplify(page: dict) -> dict:
    """Flatten a Notion clip-candidate page into a small dict for the review queue."""
    p = page.get("properties", {})

    def text(prop):
        arr = prop.get("title") or prop.get("rich_text") or []
        return "".join(t.get("plain_text", t.get("text", {}).get("content", "")) for t in arr)

    return {
        "page_id": page.get("id"),
        "title": text(p.get("Clip Title", {})),
        "timestamp": text(p.get("VOD Timestamp", {})),
        "confidence": p.get("AI Confidence", {}).get("number"),
        "signals": [s["name"] for s in p.get("Signals That Fired", {}).get("multi_select", [])],
        "justification": text(p.get("AI Justification", {})),
        "brief": text(p.get("Editing Brief", {})),
    }
