from pathlib import Path

import market_regime


def test_market_regime_is_imported_from_the_checkout_under_test():
    # The shared .venv installs the package editable from the checkout it was created
    # in, so a run in another worktree would otherwise test that copy's code instead
    # of its own.
    checkout_src = (Path(__file__).resolve().parents[1] / "src").resolve()
    imported_from = Path(market_regime.__file__).resolve()
    assert imported_from.is_relative_to(checkout_src), (
        f"market_regime was imported from {imported_from}, not from {checkout_src}"
    )
