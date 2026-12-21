from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Job:
    id: str
    title: str
    company: str
    url: str
    date_text: str = ""
    deadline: str = ""
    summary: str = ""
    description: str = ""
    salary: str = ""

    # How this employer wants to receive an application. Populated by
    # scraper.enrich_job from the vacancy detail endpoint; empty for sources
    # that do not expose it (the global remote boards only give a link).
    apply_email: str = ""
    apply_link: str = ""
    apply_phone: str = ""
    request_type: str = ""

    @property
    def full_text(self) -> str:
        return "\n".join(
            part
            for part in [self.title, self.company, self.summary, self.description]
            if part
        )

    @property
    def apply_channel(self) -> str:
        """Which lane this listing belongs in.

        "email"  - an address is published, so the whole application is one mail
                   and the bot can send it.
        "portal" - an external form / ATS; a person has to work through it.
        "phone"  - no written channel at all; the person has to call.
        "unknown" - the listing was never enriched, or publishes nothing.
        """
        if self.apply_email:
            return "email"
        if self.apply_link:
            return "portal"
        if self.apply_phone:
            return "phone"
        return "unknown"


@dataclass(frozen=True)
class Classification:
    label: str
    confidence: int
    reason: str
    matched_concepts: list[str] = field(default_factory=list)
    source: str = "heuristic"

    @property
    def should_notify(self) -> bool:
        return self.label in {"HIGH_MATCH", "MAYBE_MATCH"}
