"""The research cutoff and the sealed verification block, defined once.

Scope spec v0.6 §4 splits the history into three chronological segments and says
that research scores, reports and logs stop at the end of the judgment window.
The evaluation-loop spec (§2.1, §2.5) names the same boundary and reserves the
block after it for one frozen replay, scored only by the verifier.

Two modules need those dates: the classifier, which must not label or summarise
past the cutoff without an explicit opt-in, and MARK-4's cutoff-aware loader
(evaluation-loop spec R3), which refuses a store holding a later row. Keeping
them here means neither carries its own copy, and a boundary change is one edit
that both see.
"""

from __future__ import annotations

from datetime import date

# The last session research may label, score, print or log (scope spec §4).
RESEARCH_CUTOFF = date(2020, 12, 31)

# The sealed verification block: one frozen historical replay (evaluation-loop
# spec §2.5). It starts on the first session after the cutoff.
SEALED_START = date(2021, 1, 4)
SEALED_END = date(2026, 12, 11)
SEALED_WINDOW: tuple[date, date] = (SEALED_START, SEALED_END)


def is_sealed(day: date) -> bool:
    """Whether ``day`` lies inside the sealed verification block."""
    return SEALED_START <= day <= SEALED_END


def capped(day: date) -> date:
    """``day`` moved back to the research cutoff when it lies past it."""
    return min(day, RESEARCH_CUTOFF)
