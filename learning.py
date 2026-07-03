"""
Learning loop.

This is what makes detection get *more tailored the longer you run it*. After editors
review clips, their decisions live in the Editor Feedback database. This module reads
those decisions, attributes them to the signals that fired on each clip, and nudges the
streamer's signal weights accordingly. Run it periodically (e.g. weekly per creator).

The core `adjust_weights` is a pure function — easy to test and reason about. The Notion
plumbing (collect_feedback_events) lives in notion_bridge.py.
"""

from __future__ import annotations

from profile import StreamerProfile, SIGNAL_TYPES

LEARNING_RATE = 0.05      # how hard each feedback batch moves a weight
W_MIN, W_MAX = 0.0, 2.0   # weights stay in this range

# Directional contribution of one (decision, signal-correctness) pair to a signal's weight.
def _contribution(decision: str, signal_correct: str) -> float:
    d = (decision or "").lower()
    c = (signal_correct or "").lower()
    if d == "approved":
        return {"yes": 1.0, "partially": 0.3, "no": 0.0}.get(c, 0.5)
    if d == "re-trimmed":
        return 0.5   # the moment was right even if the cut needed work
    if d == "rejected":
        return {"no": -1.0, "partially": -0.5, "yes": -0.3}.get(c, -0.7)
    return 0.0


def adjust_weights(profile: StreamerProfile, feedback_events: list[dict]) -> StreamerProfile:
    """
    feedback_events: list of dicts like
      {"signals": ["clutch_play", "chat_velocity"], "decision": "Approved", "signal_correct": "Yes"}
    Returns the same profile object with updated signal_weights.
    """
    net = {s: 0.0 for s in SIGNAL_TYPES}
    for ev in feedback_events:
        score = _contribution(ev.get("decision", ""), ev.get("signal_correct", ""))
        for sig in ev.get("signals", []):
            if sig in net:
                net[sig] += score

    for sig in SIGNAL_TYPES:
        old = profile.weight_for(sig)
        new = old + LEARNING_RATE * net[sig]
        profile.signal_weights[sig] = round(max(W_MIN, min(W_MAX, new)), 3)
    return profile


def run_learning(profile_path: str, bridge, creator_page_id: str | None = None,
                 save: bool = True) -> StreamerProfile:
    """Load a profile, pull this creator's feedback from Notion, adjust, and save."""
    profile = StreamerProfile.from_json(profile_path)
    creator_id = creator_page_id or profile.notion_page_id
    events = bridge.collect_feedback_events(creator_id)
    adjust_weights(profile, events)
    if save:
        profile.to_json(profile_path)
    return profile
