import importlib.util
from pathlib import Path

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "learning_examples/02_market_data/get_private_company_markets.py"
)
spec = importlib.util.spec_from_file_location("private_markets", SCRIPT)
private_markets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(private_markets)


def level(px, sz=1):
    return {"px": str(px), "sz": str(sz)}


def test_depth_is_unknown_when_one_side_is_empty():
    spread, depth = private_markets.book_summary([level(99.5, 2)], [])
    assert spread is None
    assert depth is None
    assert private_markets.depth_text(depth) == "-"


def test_depth_counts_levels_within_the_band():
    spread, depth = private_markets.book_summary(
        [level(99.5, 2), level(90)], [level(100.5), level(120)]
    )
    assert round(spread, 4) == 0.01
    assert depth == ((199.0, False), (100.5, False))
    assert private_markets.depth_text(depth) == "$199 / $100"


def test_depth_is_marked_as_a_minimum_when_the_snapshot_ends_inside_the_band():
    bids = [level(100 - i * 0.01) for i in range(private_markets.BOOK_LEVELS)]
    _, depth = private_markets.book_summary(bids, [level(100.01)])
    assert depth[0][1] is True
    assert depth[1][1] is False
    assert private_markets.depth_text(depth).startswith("$1,998+ / ")


def test_markets_without_a_category_are_found_by_their_funding_multiplier():
    universe = [
        {"name": "xyz:OPENAI"},
        {"name": "xyz:SSI"},
        {"name": "xyz:NVDA"},
        {"name": "xyz:OURA", "isDelisted": True},
    ]
    multipliers = [["xyz:OPENAI", "0.005"], ["xyz:OURA", "0.005"], ["xyz:SSI", "0.005"], ["xyz:NVDA", "0.5"]]
    assert private_markets.candidates(universe, multipliers) == {"xyz:OPENAI", "xyz:SSI"}


def test_a_market_priced_per_share_is_not_a_valuation():
    assert private_markets.is_valuation({"description": "quoted in billions of USD"})
    assert not private_markets.is_valuation({"description": "references 1 share, quoted in USD"})


def test_a_market_without_a_description_is_kept():
    assert private_markets.is_valuation(None)
