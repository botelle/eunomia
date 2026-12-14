"""Tests for config/model-prices.json's shape and bin/fleet-reviews' reading of
it (plan 0197 D4).

Loaded the same way fleet-reviews reads its own siblings — by path, not by
package name, since this tool runs from a pinned worktree."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin"
CONFIG = Path(__file__).resolve().parent.parent / "config"
SHIPPED = CONFIG / "model-prices.json"


def _load():
    loader = importlib.machinery.SourceFileLoader("fleet_reviews_prices", str(BIN / "fleet-reviews"))
    spec = importlib.util.spec_from_loader("fleet_reviews_prices", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


# The owner-approved table, plan 0197 D4, verbatim. `None` throughout means
# "the page does not give this price" (long-context fields omitted entirely on
# a row with no `long_context` block mean the same thing).
_SHIPPED_TABLE = [
    {"model": "claude-fable-5-1", "effective_from": None,
     "input": 10.00, "cached_input": 0.25, "cache_write_short": 12.50,
     "cache_write_long": 20.00, "output": 50.00, "long_context": None},
    # Added 2026-12-02 (owner asked for the row after bridging fable to 5.2):
    # the pricing page's Claude Fable 5.2 row, no long-context premium.
    {"model": "claude-fable-5-2", "effective_from": None,
     "input": 8.00, "cached_input": 0.20, "cache_write_short": 10.00,
     "cache_write_long": 16.00, "output": 40.00, "long_context": None},
    {"model": "claude-opus-5-5", "effective_from": None,
     "input": 4.00, "cached_input": 0.20, "cache_write_short": 5.00,
     "cache_write_long": 8.00, "output": 20.00, "long_context": None},
    {"model": "claude-sonnet-5-5", "effective_from": None,
     "input": 2.00, "cached_input": 0.10, "cache_write_short": 2.50,
     "cache_write_long": 4.00, "output": 10.00, "long_context": None},
    {"model": "claude-sonnet-5", "effective_from": None,
     "input": 2.00, "cached_input": 0.20, "cache_write_short": 2.50,
     "cache_write_long": 4.00, "output": 10.00, "long_context": None},
    {"model": "gpt-6-astra", "effective_from": None,
     "input": 10.00, "cached_input": 1.00, "cache_write_short": 12.50,
     "cache_write_long": 25.00, "output": 50.00,
     "long_context": {"threshold_input_tokens": 272000, "input": 20.00,
                       "cached_input": 2.00, "cache_write_short": 25.00,
                       "cache_write_long": 50.00, "output": 75.00}},
    {"model": "gemini-4-argon-high", "effective_from": None,
     "input": 2.00, "cached_input": 0.10, "cache_write_short": None,
     "cache_write_long": None, "output": 10.00, "long_context": None},
    {"model": "gemini-4-argon-high", "effective_from": "2026-12-01",
     "input": 4.00, "cached_input": 0.20, "cache_write_short": None,
     "cache_write_long": None, "output": 20.00, "long_context": None},
    {"model": "gemini-4-neon-high", "effective_from": None,
     "input": 3.00, "cached_input": 0.15, "cache_write_short": None,
     "cache_write_long": None, "output": 15.00, "long_context": None},
    {"model": "gemini-4-carbon-high", "effective_from": None,
     "input": 2.00, "cached_input": 0.10, "cache_write_short": None,
     "cache_write_long": None, "output": 10.00, "long_context": None},
    {"model": "gemini-4-carbon-high", "effective_from": "2026-12-01",
     "input": 4.00, "cached_input": 0.20, "cache_write_short": None,
     "cache_write_long": None, "output": 20.00, "long_context": None},
]
_PRICE_KEYS = ("effective_from", "input", "cached_input", "cache_write_short",
              "cache_write_long", "output", "long_context")


def test_shipped_file_equals_d4s_table():
    mod = _load()
    rows = mod.load_prices(SHIPPED)
    got = [{k: r.get(k) for k in ("model",) + _PRICE_KEYS} for r in rows]
    assert got == _SHIPPED_TABLE
    # No entry for muse-wonder-1.0 (D4): Meta publishes no official per-token
    # price, so it must stay absent, not a row of nulls.
    assert "muse-wonder-1.0" not in {r["model"] for r in rows}


def test_every_shipped_row_has_checked_on_and_source():
    mod = _load()
    for row in mod.load_prices(SHIPPED):
        assert row.get("checked_on"), row
        assert row.get("source", "").startswith("https://"), row


def test_rejects_a_missing_checked_on(tmp_path):
    mod = _load()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"model": "x", "source": "https://x", "input": 1}]))
    try:
        mod.load_prices(bad)
        assert False, "a missing checked_on must be rejected"
    except mod.PriceFileError:
        pass


def test_rejects_a_missing_source(tmp_path):
    mod = _load()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"model": "x", "checked_on": "2026-11-03", "input": 1}]))
    try:
        mod.load_prices(bad)
        assert False, "a missing source must be rejected"
    except mod.PriceFileError:
        pass


def test_rejects_a_negative_price(tmp_path):
    mod = _load()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"model": "x", "checked_on": "2026-11-03",
                                "source": "https://x", "input": -1}]))
    try:
        mod.load_prices(bad)
        assert False, "a negative price must be rejected"
    except mod.PriceFileError:
        pass


def test_rejects_a_negative_long_context_price(tmp_path):
    mod = _load()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([{"model": "x", "checked_on": "2026-11-03",
                                "source": "https://x",
                                "long_context": {"threshold_input_tokens": 1000,
                                                  "output": -5}}]))
    try:
        mod.load_prices(bad)
        assert False, "a negative long_context price must be rejected"
    except mod.PriceFileError:
        pass


def test_rejects_two_entries_for_one_model_with_the_same_effective_from(tmp_path):
    mod = _load()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps([
        {"model": "x", "effective_from": None, "checked_on": "2026-11-03", "source": "https://x"},
        {"model": "x", "effective_from": None, "checked_on": "2026-11-04", "source": "https://x"},
    ]))
    try:
        mod.load_prices(bad)
        assert False, "a duplicate (model, effective_from) must be rejected"
    except mod.PriceFileError:
        pass


def test_a_run_before_december_prices_gemini_argon_high_at_the_earlier_rate():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    row = mod._price_row_for(prices, "gemini-4-argon-high", "2026-11-30T23:59:59Z")
    assert (row["input"], row["output"]) == (2.00, 10.00)


def test_a_run_on_december_first_prices_gemini_argon_high_at_the_new_rate():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    row = mod._price_row_for(prices, "gemini-4-argon-high", "2026-12-01T00:00:00Z")
    assert (row["input"], row["output"]) == (4.00, 20.00)


def test_gemini_argon_medium_aliases_to_the_same_rows_as_high():
    """The page prices the model, not the effort level (D4's own note)."""
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    before = mod._price_row_for(prices, "gemini-4-argon-medium", "2026-11-30T00:00:00Z")
    after = mod._price_row_for(prices, "gemini-4-argon-medium", "2026-12-01T00:00:00Z")
    assert (before["input"], before["output"]) == (2.00, 10.00)
    assert (after["input"], after["output"]) == (4.00, 20.00)


def test_gemini_neon_has_one_rate_at_every_effort_level():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    for model in ("gemini-4-neon-low", "gemini-4-neon-medium",
                  "gemini-4-neon-high", "gemini-4-neon-xhigh"):
        for when in ("2026-11-30T00:00:00Z", "2026-12-01T00:00:00Z"):
            row = mod._price_row_for(prices, model, when)
            assert (row["input"], row["cached_input"], row["output"]) == (3.00, 0.15, 15.00), (model, when)


def test_gemini_carbon_moves_to_the_new_rate_on_december_first():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    for model in ("gemini-4-carbon-low", "gemini-4-carbon-medium", "gemini-4-carbon-high"):
        before = mod._price_row_for(prices, model, "2026-11-30T23:59:59Z")
        after = mod._price_row_for(prices, model, "2026-12-01T00:00:00Z")
        assert (before["input"], before["output"]) == (2.00, 10.00), model
        assert (after["input"], after["output"]) == (4.00, 20.00), model


def test_a_model_with_no_price_row_returns_none():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    assert mod._price_row_for(prices, "muse-wonder-1.0", "2026-11-05T00:00:00Z") is None


def test_cost_for_sums_the_four_buckets_at_their_own_rate():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    # claude-sonnet-5-5: input 2.00, cached 0.10, cache_write_short 2.50, output 10.00
    cost, priced_as = mod.cost_for(prices, "claude-sonnet-5-5", "2026-11-05T00:00:00Z",
                                   1_000_000, 1_000_000, 1_000_000, 1_000_000)
    assert cost == 2.00 + 0.10 + 2.50 + 10.00
    assert priced_as is None


def test_cost_for_is_none_without_a_price_or_without_any_usage(tmp_path, monkeypatch):
    # No fleet.db at all: fleet-families' own `previous_for` returns None for
    # every id, so a model with no row (and no DB to chain through) stays —.
    monkeypatch.setenv("FLEET_DB", str(tmp_path / "no-such.db"))
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    assert mod.cost_for(prices, "muse-wonder-1.0", "2026-11-05T00:00:00Z", 1, 0, 0, 1) == (None, None)
    assert mod.cost_for(prices, "claude-sonnet-5-5", "2026-11-05T00:00:00Z",
                        None, None, None, None) == (None, None)


def test_cost_for_switches_to_the_long_context_tier_past_the_threshold():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    d = "2026-11-05T00:00:00Z"
    under, _ = mod.cost_for(prices, "gpt-6-astra", d, 271_999, 0, 0, 0, per_request=True)
    over, _ = mod.cost_for(prices, "gpt-6-astra", d, 272_001, 0, 0, 0, per_request=True)
    assert under == 271_999 * 10.00 / 1_000_000
    assert over == 272_001 * 20.00 / 1_000_000


def test_whole_run_totals_price_at_the_base_rate_whatever_their_size():
    mod = _load()
    prices = mod.load_prices(SHIPPED)
    d = "2026-11-05T00:00:00Z"
    assert mod.cost_for(prices, "gpt-6-astra", d, 272_001, 0, 0, 0)[0] == 272_001 * 10.00 / 1_000_000


def _report(tmp_path, capsys, usage_in):
    import sqlite3
    mod = _load()
    con = sqlite3.connect(":memory:")
    con.executescript(mod.SCHEMA)
    mod._migrate(con)
    con.execute("INSERT INTO review (forgejo_id, reviewer, repo, pr, model, verdict, submitted_at, usage_in, usage_cached,"
                " usage_cache_write, usage_out) VALUES (1, 'rev', 'o/r', 1, 'gpt-6-astra', 'APPROVED',"
                " '2026-11-05T00:00:00Z', ?, 0, 0, 10)", (usage_in,))
    mod.report(con)
    return capsys.readouterr().out


def test_report_footer_appears_only_when_a_review_crosses_the_threshold(tmp_path, capsys):
    assert "understated" in _report(tmp_path, capsys, 300_000)
    assert "understated" not in _report(tmp_path, capsys, 1_000)
