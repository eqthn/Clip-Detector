"""
Streamer profile.

This is the object that makes detection *tailored*. Each client creator gets one.
It maps directly to the "Creator Profiles" + signal-weight columns in Notion, and it
is the thing that gets sharpened over time by editor feedback (raise/lower weights,
add bangers, extend the avoid-list).

Start every new client from `default_profile()` and edit. After ~20-30 review
sessions the weights and few-shot bangers should look quite different per creator.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path


# The signal vocabulary. These names must stay in sync with the
# "Signals That Fired" multi-select in the Clip Candidates Notion DB.
SIGNAL_TYPES = [
    "emotional_spike",   # voice/tone/energy jumps (shock, hype, rage, awe)
    "narrative_peak",    # a setup that pays off — a story or bit lands
    "chat_velocity",     # live chat reacted hard in real time
    "audio_spike",       # the streamer got loud / laughed / shouted
    "clutch_play",       # a high-skill or high-stakes gameplay moment
    "funny_moment",      # comedic — a joke, a deadpan line, a fail
    "unexpected",        # something nobody saw coming
]


@dataclass
class StreamerProfile:
    name: str
    niche: str                       # e.g. "FPS / Valorant", "Just Chatting"
    personality: str                 # 1-3 sentences: humor style, on-stream persona
    audience: str                    # who watches and what they show up for

    # Notion page ID of this creator's row in the Creator Profiles database.
    # The bridge uses it to link clip candidates back to the creator. Filled in
    # at onboarding (or auto-resolved by name via NotionBridge.find_creator).
    notion_page_id: str | None = None

    # Signal weights, 0.0–2.0. 1.0 = neutral. >1 means "this streamer's bangers
    # tend to come from this kind of moment"; <1 means "rarely clips well for them".
    # These are the numbers editor feedback nudges over time.
    signal_weights: dict = field(default_factory=lambda: {s: 1.0 for s in SIGNAL_TYPES})

    # Few-shot anchors: past clips that did well. Even 3-5 sharpens detection a lot.
    bangers: list = field(default_factory=list)   # list of short text descriptions

    # Things that look clipable but reliably flop for this creator.
    avoid: list = field(default_factory=list)

    # Output preferences
    platforms: list = field(default_factory=lambda: ["TikTok", "Reels", "Shorts"])
    target_length_sec: tuple = (20, 40)   # preferred clip length range

    def weight_for(self, signal: str) -> float:
        return float(self.signal_weights.get(signal, 1.0))

    def to_json(self, path: str | Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def from_json(cls, path: str | Path) -> "StreamerProfile":
        data = json.loads(Path(path).read_text())
        # tuples come back as lists from JSON; normalize the length range
        if "target_length_sec" in data and isinstance(data["target_length_sec"], list):
            data["target_length_sec"] = tuple(data["target_length_sec"])
        return cls(**data)


def default_profile(name: str = "New Creator", niche: str = "Variety") -> StreamerProfile:
    """A neutral starting point. Edit weights/bangers/avoid per client during onboarding."""
    return StreamerProfile(
        name=name,
        niche=niche,
        personality="Describe their on-stream persona and sense of humor here.",
        audience="Describe who watches and what they show up for here.",
    )
