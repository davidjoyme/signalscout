"""Signal packs: YAML files that say which hiring patterns mean buying intent."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import config


@dataclass
class Signal:
    key: str
    label: str
    weight: float
    title: list[re.Pattern]
    body: list[re.Pattern]
    description: str = ""


@dataclass
class Match:
    signal_key: str
    label: str
    weight: float
    source: str  # 'title' | 'body'
    terms: list[str]


@dataclass
class Pack:
    name: str
    title: str
    description: str
    signals: list[Signal]
    exclude: list[re.Pattern] = field(default_factory=list)
    min_body_hits: int = 2
    body_weight: float = 0.4
    llm_instructions: str = ""
    raw: dict = field(default_factory=dict, repr=False)

    def signal(self, key: str) -> Signal | None:
        return next((s for s in self.signals if s.key == key), None)

    def match(self, title: str, body: str = "") -> list[Match]:
        """Return every signal this posting triggers (at most one Match per signal)."""
        title = title or ""
        body = body or ""
        if any(p.search(title) for p in self.exclude):
            return []
        out: list[Match] = []
        for s in self.signals:
            hits = [m.group(0) for p in s.title if (m := p.search(title))]
            if hits:
                out.append(Match(s.key, s.label, s.weight, "title", _uniq(hits)))
                continue
            if s.body:
                body_hits = [m.group(0).lower() for p in s.body if (m := p.search(body))]
                if len(body_hits) >= self.min_body_hits:
                    out.append(
                        Match(s.key, s.label, round(s.weight * self.body_weight, 3), "body",
                              _uniq(body_hits))
                    )
        return out


def _uniq(items: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for i in items:
        seen.setdefault(i.lower(), None)
    return list(seen)


def _compile(patterns: list[str] | None) -> list[re.Pattern]:
    return [re.compile(p, re.IGNORECASE) for p in (patterns or [])]


def load_pack(path: Path) -> Pack:
    raw = yaml.safe_load(path.read_text())
    signals = [
        Signal(
            key=s["key"],
            label=s["label"],
            weight=float(s.get("weight", 1.0)),
            title=_compile(s.get("title")),
            body=_compile(s.get("body")),
            description=(s.get("description") or s["label"]).strip(),
        )
        for s in raw["signals"]
    ]
    return Pack(
        name=raw["name"],
        title=raw.get("title", raw["name"]),
        description=raw.get("description", ""),
        signals=signals,
        exclude=_compile(raw.get("exclude")),
        min_body_hits=int(raw.get("min_body_hits", 2)),
        body_weight=float(raw.get("body_weight", 0.4)),
        llm_instructions=(raw.get("llm_instructions") or "").strip(),
        raw=raw,
    )


def load_all(packs_dir: Path | None = None) -> dict[str, Pack]:
    d = packs_dir or config.PACKS_DIR
    packs = [load_pack(p) for p in sorted(d.glob("*.yaml"))]
    return {p.name: p for p in packs}
