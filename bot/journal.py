"""Alerts journal: what happened to the price after each alert we actually sent.

Until now only the paper agent's trades were tracked, so the alert thresholds
(score, volume ratio, price band) could not be calibrated on real outcomes.
Every sent news/volume alert is recorded in the (encrypted) state with the
price at alert time, and later runs fill in the price ~1 hour, ~1 day and
~5 days after the alert, with the return since the alert.

No extra Telegram messages are sent from here; the owner can ask for the
summary with /journal. Entries are pruned so the state stays small.

Privacy: the journal lives only inside the encrypted state (state.bin on the
`state` branch). It is never written to the public repo. export() below is
the documented JSON schema for syncing the journal to an external tracker
app; whoever syncs it reads it from the decrypted state, not from GitHub.
"""
import statistics
import time
from datetime import datetime, timezone

HORIZONS = (("h1", 3600), ("d1", 86400), ("d5", 5 * 86400))
HORIZON_HE = {"h1": "אחרי שעה", "d1": "אחרי יום", "d5": "אחרי 5 ימים"}
MAX_ENTRIES = 3000          # hard cap on journal size in the state
KEEP_DONE_DAYS = 90         # finished entries older than this are dropped
MAX_PRICE_FETCHES = 20      # per run, so a backlog cannot stall the bot
MISS_AFTER_SEC = 2 * 86400  # give up on a horizon this long after it was due


def _entries(st):
    return st.setdefault("journal", [])


def record(st, sym, src, score=None, price=None, vol_ratio=None, title="",
           item_id=None, kind="news", now=None):
    """Record one alert that was actually sent. Returns the entry (or None)."""
    if not sym:
        return None
    now = time.time() if now is None else now
    entries = _entries(st)
    if item_id and any(e.get("id") == item_id for e in entries):
        return None                      # already journaled (e.g. a retried run)
    entry = {
        "id": item_id or f"{kind}:{sym}:{int(now)}",
        "ts": now,
        "sym": sym,
        "src": src,
        "kind": kind,
        "score": score,
        "price": price,
        "vol_x": round(vol_ratio, 2) if vol_ratio else None,
        "title": (title or "")[:160],
        "after": {},                     # horizon -> {"p", "ret", "ts"} / {"miss": True}
    }
    entries.append(entry)
    _prune(st, now)
    return entry


def _done(entry):
    return all(h in entry["after"] for h, _ in HORIZONS)


def _prune(st, now):
    entries = _entries(st)
    cutoff = now - KEEP_DONE_DAYS * 86400
    kept = [e for e in entries if not (_done(e) and e["ts"] < cutoff)]
    if len(kept) > MAX_ENTRIES:
        kept = kept[-MAX_ENTRIES:]
    st["journal"] = kept


def update(st, price_fn, now=None):
    """Fill in due horizon prices. price_fn(sym) -> price or None.

    Returns how many horizon results were filled. Never raises on a bad
    price_fn result; a horizon that stays unpriced long past its due time is
    marked as missed so it is not retried forever.
    """
    now = time.time() if now is None else now
    filled = 0
    fetches = 0
    cache = {}
    for entry in _entries(st):
        if not entry.get("price"):
            continue                     # no baseline price: nothing to compare
        for name, delay in HORIZONS:
            if name in entry["after"] or now < entry["ts"] + delay:
                continue
            sym = entry["sym"]
            if sym not in cache:
                if fetches >= MAX_PRICE_FETCHES:
                    return filled
                fetches += 1
                try:
                    cache[sym] = price_fn(sym)
                except Exception:
                    cache[sym] = None
            price = cache[sym]
            if price:
                entry["after"][name] = {
                    "p": price,
                    "ret": round((price / entry["price"] - 1) * 100, 2),
                    "ts": now,
                }
                filled += 1
            elif now > entry["ts"] + delay + MISS_AFTER_SEC:
                entry["after"][name] = {"p": None, "ret": None, "ts": now, "miss": True}
    _prune(st, now)
    return filled


def _returns(entries, horizon):
    return [e["after"][horizon]["ret"] for e in entries
            if horizon in e["after"] and e["after"][horizon].get("ret") is not None]


def _agg(rets):
    if not rets:
        return None
    return {"n": len(rets), "avg": round(statistics.fmean(rets), 1),
            "med": round(statistics.median(rets), 1),
            "win": round(100 * sum(1 for r in rets if r > 0) / len(rets))}


def stats(st):
    """Outcome statistics: overall per horizon, and d1 split by score/source."""
    entries = _entries(st)
    out = {"total": len(entries), "horizons": {}, "by_score": {}, "by_src": {}}
    for name, _ in HORIZONS:
        out["horizons"][name] = _agg(_returns(entries, name))
    for label, lo, hi in (("7", 7, 7), ("8", 8, 8), ("9-10", 9, 10), ("אחר", None, None)):
        if lo is None:
            group = [e for e in entries if not (e.get("score") and e["score"] >= 7)]
        else:
            group = [e for e in entries if e.get("score") and lo <= e["score"] <= hi]
        out["by_score"][label] = _agg(_returns(group, "d1"))
    for src in sorted({e["src"] for e in entries}):
        out["by_src"][src] = _agg(_returns([e for e in entries if e["src"] == src], "d1"))
    return out


def _line(label, agg):
    if not agg:
        return f"{label}: אין עדיין נתונים"
    return (f"{label}: {agg['n']} התראות · חציון {agg['med']:+.1f}% · "
            f"ממוצע {agg['avg']:+.1f}% · {agg['win']}% עלו")


def summary_text(st):
    """Hebrew /journal summary. Returns are price moves since the alert,
    before spreads/fees - a calibration aid, not a profit claim."""
    s = stats(st)
    if not s["total"]:
        return "📓 <b>יומן התראות</b>\nעוד לא נרשמו התראות ביומן. מההתראה הבאה הבוט יעקוב אחרי המחיר אחרי שעה, יום ו־5 ימים."
    lines = [f"📓 <b>יומן התראות</b> ({s['total']} התראות נרשמו)",
             "מה קרה למחיר מאז ההתראה (לפני מרווחים ועמלות):"]
    for name, _ in HORIZONS:
        lines.append("• " + _line(HORIZON_HE[name], s["horizons"][name]))
    scored = [(k, v) for k, v in s["by_score"].items() if v]
    if scored:
        lines.append("\n<b>אחרי יום, לפי ציון:</b>")
        lines += ["• " + _line(f"ציון {k}", v) for k, v in scored]
    sourced = [(k, v) for k, v in s["by_src"].items() if v]
    if len(sourced) > 1:
        lines.append("\n<b>אחרי יום, לפי מקור:</b>")
        lines += ["• " + _line(k, v) for k, v in sourced]
    return "\n".join(lines)


def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def export(st, now=None):
    """Clean JSON export of the journal for an external tracker app.

    Schema (version 1):
    {
      "v": 1,
      "exported_at": "<ISO-8601 UTC>",
      "alerts": [
        {
          "id": str,               # stable unique id of the alert
          "ts": float,             # alert time, unix seconds
          "alerted_at": str,       # alert time, ISO-8601 UTC
          "ticker": str,
          "source": str,           # SEC / OTCM / PRN / FINRA / OTCCA / VOLUME / VOLUME_MARKET
          "kind": "news"|"volume",
          "score": int|null,       # AI/rule score 1-10 (null for volume alerts)
          "price_at_alert": float|null,
          "volume_ratio": float|null,  # today's volume vs 20-day average at alert time
          "title": str,
          "after_1h": {"price": float, "return_pct": float, "checked_at": str} | null,
          "after_1d": {...} | null,    # null until due/filled (or price unavailable)
          "after_5d": {...} | null
        }
      ],
      "stats": {...}               # same aggregates as stats(), for convenience
    }
    Returns are percent price change since the alert, before spreads/fees.
    The export is derived from the encrypted state; it is not published to
    the public repo.
    """
    now = time.time() if now is None else now
    alerts = []
    for e in _entries(st):
        row = {
            "id": e["id"],
            "ts": e["ts"],
            "alerted_at": _iso(e["ts"]),
            "ticker": e["sym"],
            "source": e["src"],
            "kind": e.get("kind", "news"),
            "score": e.get("score"),
            "price_at_alert": e.get("price"),
            "volume_ratio": e.get("vol_x"),
            "title": e.get("title", ""),
        }
        for name, key in (("h1", "after_1h"), ("d1", "after_1d"), ("d5", "after_5d")):
            got = e["after"].get(name)
            row[key] = ({"price": got["p"], "return_pct": got["ret"],
                         "checked_at": _iso(got["ts"])}
                        if got and got.get("ret") is not None else None)
        alerts.append(row)
    return {"v": 1, "exported_at": _iso(now), "alerts": alerts, "stats": stats(st)}
