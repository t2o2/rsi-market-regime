"""The one definition of the research cutoff and the sealed verification block.

The dates are pinned here on purpose: they come from scope spec v0.6 §4 and the
evaluation-loop spec §2.1 and §2.5, and every consumer reads them from
``market_regime.segments`` instead of carrying its own copy.
"""

from datetime import date, timedelta

from market_regime import segments


def test_the_segments_match_the_spec():
    assert segments.RESEARCH_CUTOFF == date(2020, 12, 31)
    assert segments.SEALED_START == date(2021, 1, 4)
    assert segments.SEALED_END == date(2026, 12, 11)
    assert segments.SEALED_WINDOW == (segments.SEALED_START, segments.SEALED_END)
    assert segments.SEALED_START > segments.RESEARCH_CUTOFF


def test_is_sealed_marks_exactly_the_verification_block():
    assert not segments.is_sealed(segments.RESEARCH_CUTOFF)
    assert segments.is_sealed(segments.SEALED_START)
    assert segments.is_sealed(segments.SEALED_END)
    assert not segments.is_sealed(segments.SEALED_START - timedelta(days=1))
    assert not segments.is_sealed(segments.SEALED_END + timedelta(days=1))


def test_capped_moves_a_later_date_back_to_the_cutoff():
    assert segments.capped(date(2020, 3, 2)) == date(2020, 3, 2)
    assert segments.capped(segments.RESEARCH_CUTOFF) == segments.RESEARCH_CUTOFF
    assert segments.capped(date(2026, 12, 11)) == segments.RESEARCH_CUTOFF
