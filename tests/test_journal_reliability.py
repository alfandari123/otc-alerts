"""Offline tests for the alerts journal + reliability fixes.

Run:  python -m unittest discover -s tests
No network: market prices are stubbed.
"""
import json
import unittest
from unittest import mock

from bot import config, journal, main, market, state

NOW = 1_800_000_000.0


def fresh_state():
    st = state.fresh()
    st["boot"] = True
    st["owner"] = 123
    st["warm"] = ["SEC", "OTCM", "PRN", "FINRA", "OTCCA"]
    return st


def item(**kw):
    it = {"id": "sec:1", "src": "SEC", "src_label": "SEC 8-K", "syms": ["ABCD"],
          "title": "Merger announced", "url": "https://example.com/x", "ts": NOW,
          "company": "Example Inc", "text": "", "items": ()}
    it.update(kw)
    return it


class BandTest(unittest.TestCase):
    def test_below_min_price_is_not_in_band(self):
        self.assertEqual(market.band(config.MIN_PRICE / 2), "below")
        self.assertEqual(market.band(config.MIN_PRICE), "in")
        self.assertEqual(market.band(config.MAX_PRICE), "in")
        self.assertEqual(market.band(config.MAX_PRICE * 2), "above")
        self.assertEqual(market.band(None), "unknown")
        self.assertEqual(market.band(0), "unknown")


class JournalTest(unittest.TestCase):
    def test_record_dedupes_and_requires_ticker(self):
        st = fresh_state()
        e = journal.record(st, "ABCD", "SEC", score=8, price=0.001, vol_ratio=6.5,
                           title="Merger", item_id="sec:1", now=NOW)
        self.assertIsNotNone(e)
        self.assertIsNone(journal.record(st, "ABCD", "SEC", item_id="sec:1", now=NOW))
        self.assertIsNone(journal.record(st, "", "SEC", now=NOW))
        self.assertEqual(len(st["journal"]), 1)

    def test_update_fills_horizons_and_returns(self):
        st = fresh_state()
        journal.record(st, "ABCD", "SEC", score=8, price=0.001, item_id="a", now=NOW)
        # nothing due yet
        self.assertEqual(journal.update(st, lambda s: 0.002, now=NOW + 60), 0)
        # after 1h: +100%
        self.assertEqual(journal.update(st, lambda s: 0.002, now=NOW + 3600), 1)
        self.assertEqual(st["journal"][0]["after"]["h1"]["ret"], 100.0)
        # after 1d and 5d in one go
        self.assertEqual(journal.update(st, lambda s: 0.0005, now=NOW + 6 * 86400), 2)
        self.assertEqual(st["journal"][0]["after"]["d5"]["ret"], -50.0)

    def test_update_marks_missed_and_survives_bad_price_fn(self):
        st = fresh_state()
        journal.record(st, "ABCD", "SEC", price=0.001, item_id="a", now=NOW)
        def boom(sym):
            raise RuntimeError("yahoo down")
        journal.update(st, boom, now=NOW + 3600 + journal.MISS_AFTER_SEC + 1)
        self.assertTrue(st["journal"][0]["after"]["h1"].get("miss"))

    def test_stats_and_summary(self):
        st = fresh_state()
        for i, (score, ret_price) in enumerate([(8, 0.002), (8, 0.001), (9, 0.0005)]):
            journal.record(st, f"T{i}", "SEC", score=score, price=0.001,
                           item_id=f"i{i}", now=NOW)
            st["journal"][-1]["after"]["d1"] = {"p": ret_price,
                                                "ret": (ret_price / 0.001 - 1) * 100, "ts": NOW}
        s = journal.stats(st)
        self.assertEqual(s["total"], 3)
        self.assertEqual(s["horizons"]["d1"]["n"], 3)
        self.assertEqual(s["horizons"]["d1"]["med"], 0.0)
        self.assertEqual(s["by_score"]["8"]["n"], 2)
        self.assertIn("יומן התראות", journal.summary_text(st))

    def test_export_schema_is_json_serializable(self):
        st = fresh_state()
        journal.record(st, "ABCD", "SEC", score=8, price=0.001, vol_ratio=6.5,
                       title="Merger", item_id="sec:1", now=NOW)
        journal.update(st, lambda s: 0.0015, now=NOW + 90000)
        out = journal.export(st, now=NOW + 90000)
        json.dumps(out)  # must not raise
        self.assertEqual(out["v"], 1)
        a = out["alerts"][0]
        self.assertEqual(a["ticker"], "ABCD")
        self.assertEqual(a["source"], "SEC")
        self.assertEqual(a["score"], 8)
        self.assertEqual(a["price_at_alert"], 0.001)
        self.assertEqual(a["volume_ratio"], 6.5)
        self.assertEqual(a["after_1d"]["return_pct"], 50.0)
        self.assertIsNone(a["after_5d"])
        self.assertTrue(a["alerted_at"].endswith("Z"))


class ProcessReliabilityTest(unittest.TestCase):
    def _run(self, st):
        run = main.Run(st, dry=True)
        run.notify = lambda text, markup=None: True
        return run

    def test_failed_evaluate_is_retried_not_seen(self):
        st = fresh_state()
        it = item()
        with mock.patch.object(main.trader, "on_item", lambda *a: None), \
             mock.patch.object(main, "evaluate", side_effect=RuntimeError("boom")):
            main.process(self._run(st), [it])
        self.assertNotIn(it["id"], st["seen"])       # not lost
        self.assertEqual(st["retry"][it["id"]], 1)

    def test_failed_evaluate_gives_up_after_max_attempts(self):
        st = fresh_state()
        it = item()
        st["retry"][it["id"]] = config.ITEM_MAX_ATTEMPTS - 1
        with mock.patch.object(main.trader, "on_item", lambda *a: None), \
             mock.patch.object(main, "evaluate", side_effect=RuntimeError("boom")):
            main.process(self._run(st), [it])
        self.assertIn(it["id"], st["seen"])          # dropped, no infinite loop
        self.assertNotIn(it["id"], st["retry"])

    def test_sent_alert_is_journaled(self):
        st = fresh_state()
        it = item()
        it["_meta"] = {"sym": "ABCD", "src": "SEC", "score": 8, "price": 0.001,
                       "vol_x": 6.5, "title": it["title"], "id": it["id"]}
        with mock.patch.object(main.trader, "on_item", lambda *a: None), \
             mock.patch.object(main, "evaluate", return_value="alert text"):
            main.process(self._run(st), [it])
        self.assertEqual(len(st["journal"]), 1)
        self.assertEqual(st["journal"][0]["sym"], "ABCD")
        self.assertEqual(st["journal"][0]["score"], 8)
        self.assertIn(it["id"], st["seen"])

    def test_unsent_alert_is_not_journaled(self):
        st = fresh_state()
        it = item()
        run = self._run(st)
        run.notify = lambda text, markup=None: False
        with mock.patch.object(main.trader, "on_item", lambda *a: None), \
             mock.patch.object(main, "evaluate", return_value="alert text"):
            main.process(run, [it])
        self.assertEqual(st["journal"], [])
        self.assertNotIn(it["id"], st["seen"])


class EvaluateBandTest(unittest.TestCase):
    def test_below_min_price_no_alert_unless_watchlist(self):
        st = fresh_state()
        run = main.Run(st, dry=True)
        it = item(title="Company announces merger agreement")
        with mock.patch.object(main.market, "price", return_value=config.MIN_PRICE / 2), \
             mock.patch.object(main.market, "volume_ratio", return_value=None):
            self.assertIsNone(main.evaluate(run, dict(it)))
        st["watch"] = ["ABCD"]   # his own stock still alerts
        with mock.patch.object(main.market, "price", return_value=config.MIN_PRICE / 2), \
             mock.patch.object(main.market, "volume_ratio", return_value=None), \
             mock.patch.object(main, "_dil", return_value=None), \
             mock.patch.object(main, "_demo", return_value=[]), \
             mock.patch.object(main.market, "liquidity_lines", return_value=[]), \
             mock.patch.object(main.ai, "usable", return_value=False):
            self.assertIsNotNone(main.evaluate(run, dict(it)))


if __name__ == "__main__":
    unittest.main()
