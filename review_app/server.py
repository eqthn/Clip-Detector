"""
Review queue backend (stage 6).

Serves the editor review interface and brokers decisions to Notion via notion_bridge.

  GET  /                 -> the review UI
  GET  /api/queue        -> candidates awaiting review (newest-highest-confidence first)
  POST /api/review       -> record a decision (updates Review Status + logs feedback)

Run:
    cd review_app && python server.py        # http://localhost:8000

Modes:
  - If NOTION_TOKEN is set, it reads/writes your real Clip Candidates + Editor Feedback.
  - If not, it runs in DEMO mode off sample_queue.json so the UI is fully clickable
    offline (decisions just clear the card locally). Great for trying the workflow.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# allow importing notion_bridge from the parent package dir
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HERE = Path(__file__).resolve().parent
DEMO = not os.environ.get("NOTION_TOKEN")

app = FastAPI(title="Clip review queue")

_bridge = None
_demo_queue: list[dict] = []


def bridge():
    global _bridge
    if _bridge is None:
        from notion_bridge import NotionBridge
        _bridge = NotionBridge()
    return _bridge


def _load_demo() -> list[dict]:
    global _demo_queue
    if not _demo_queue:
        _demo_queue = json.loads((HERE / "sample_queue.json").read_text())
    return _demo_queue


@app.get("/", response_class=HTMLResponse)
def index():
    return (HERE / "static" / "index.html").read_text()


@app.get("/api/queue")
def queue():
    if DEMO:
        return JSONResponse({"demo": True, "items": _load_demo()})
    return JSONResponse({"demo": False, "items": bridge().pull_pending()})


@app.post("/api/review")
async def review(req: Request):
    body = await req.json()
    page_id = body.get("page_id")
    decision = body.get("decision")           # Approved | Rejected | Re-trimmed
    editor = body.get("editor", "Editor 1")
    why = body.get("why", "")
    signal_correct = body.get("signal_correct", "Yes")

    status_map = {"Approved": "Approved", "Rejected": "Rejected", "Re-trimmed": "Re-trim"}
    status = status_map.get(decision, "Pending review")

    if DEMO:
        global _demo_queue
        _demo_queue = [c for c in _load_demo() if c.get("page_id") != page_id]
        return {"ok": True, "demo": True, "remaining": len(_demo_queue)}

    b = bridge()
    b.set_review(page_id, status)
    b.log_feedback(page_id, editor=editor, decision=decision, why=why,
                   signal_correct=signal_correct)
    return {"ok": True}


app.mount("/static", StaticFiles(directory=str(HERE / "static")), name="static")


if __name__ == "__main__":
    import uvicorn
    mode = "DEMO (no NOTION_TOKEN)" if DEMO else "LIVE (Notion)"
    print(f"Review queue running in {mode} at http://localhost:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)
