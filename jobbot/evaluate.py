"""Measure match quality on labelled listings: python -m jobbot.evaluate

Run it after changing the prompt, the model or the keyword rules. "Wrong yes" is
the number that matters most, because a yes can turn into an application.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from .classifier import heuristic_classify
from .cli import judge_az
from .config import load_config
from .models import Job

GOLDEN = Path(__file__).resolve().parent.parent / "tests" / "golden_az.json"
EXPECTED = {"yes": "HIGH_MATCH", "maybe": "MAYBE_MATCH", "no": "NO_MATCH"}


def report(name: str, rows: list[dict], got: dict[str, str]) -> None:
    judged = [row for row in rows if row["id"] in got]
    exact = sum(got[r["id"]] == EXPECTED[r["expected"]] for r in judged)
    wrong_yes = [r for r in judged if got[r["id"]] == "HIGH_MATCH" and r["expected"] == "no"]
    missed = [r for r in judged if got[r["id"]] == "NO_MATCH" and r["expected"] == "yes"]
    print(
        f"\n{name}: {exact}/{len(judged)} exact, {len(wrong_yes)} wrong yes, "
        f"{len(missed)} missed, {len(rows) - len(judged)} not judged"
    )
    for row in judged:
        if got[row["id"]] != EXPECTED[row["expected"]]:
            print(f"  expected {row['expected']:5} got {got[row['id']]:11} {row['title'][:60]}")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    rows = json.loads(GOLDEN.read_text(encoding="utf-8"))
    jobs = [
        Job(id=r["id"], title=r["title"], company=r["company"], url="", description=r["description"])
        for r in rows
    ]
    report("Keyword rules", rows, {j.id: heuristic_classify(j).label for j in jobs})
    verdicts = judge_az(load_config(), jobs, log=lambda line: print(line) if "batch" in line else None)
    report("LLM judge", rows, {key: value.label for key, value in verdicts.items()})


if __name__ == "__main__":
    main()
