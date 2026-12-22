"""One run of the OTC alerts bot (GitHub Actions starts it every ~5 minutes).

Local testing (prints alerts instead of sending them):
    python -m bot.main --dry
    python -m bot.main --dry --all --watch ABCD,EFGH     # treat everything as new
"""
import argparse
import html
import re
import sys
import time

from . import ai, atm_trader, config, deal, demotion, dilution, group, inbox, journal, journal_export, market, radar, rules, schwab, state, telegram, trader, xchan, xfeed
from .net import short_err
from .sources import finra, otcm, prnews, sec
from .util import esc, et_now, fmt_price, il_time, log

SOURCES = [("OTC Markets", otcm), ("SEC", sec), ("FINRA", finra), ("PR Newswire", prnews)]
ENRICH = {"SEC": sec.enrich, "PRN": prnews.enrich, "OTCM": otcm.enrich}
SOURCE_EVERY_SEC = {"FINRA": 900}    # FINRA's daily list changes rarely: no need to ask every minute
TEMPLATED = ("FINRA", "OTCCA")       # events with a fixed message (no AI needed)
HIGH_TIERS = ("QX", "QB")            # OTCQX/OTCQB require a bid of $0.01 or more
TICKER_OK = re.compile(r"^[A-Z][A-Z0-9.]{0,9}$")
ICON = {"positive": "🟢", "negative": "🔴", "neutral": "⚪"}

HELP = """🤖 <b>בוט התראות OTC</b>

<b>פקודות:</b>
/add ABCD EFGH – הוספת מניות לרשימה שלך
/remove ABCD – הסרת מניה מהרשימה
/list – הרשימה שלך
/expert – כמה ימים נשארו לכל מניה עד סכנת Expert Market
/status – מצב הבוט והמקורות
/test – הודעת ניסיון
/portfolio – התיק הווירטואלי של סוכן המסחר
/trades – 10 המכירות האחרונות של הסוכן
/dashboard – מסך המסחר (גרפים, פוזיציות, היסטוריה)
/schwab – מצב החיבור ל-Schwab + כפתור התחברות
/stop – הסוכן מפסיק לקנות (ממשיך לנהל מה שבידיו) · /go – חוזר לקנות
/group – טבלת האמינות של קבוצת Elevate Trading · <code>/group off</code> / <code>on</code> – השתקה / החזרה
/journal – יומן התראות: מה קרה למחיר אחרי כל התראה (שעה / יום / 5 ימים)
/help – העזרה הזו
אפשר גם בעברית: <code>הוסף ABCD</code> · <code>הסר ABCD</code> · <code>רשימה</code> · <code>תיק</code> · <code>עסקאות</code> · <code>מסך</code> · <code>שוואב</code> · <code>עצור</code> · <code>המשך</code> · <code>קבוצה</code>

<b>סוכן מסחר (כסף וירטואלי, $5,000, עמלת Schwab $6.95 לפעולה):</b>
קונה אחרי חדשה חיובית חזקה רק ביחס 1:3 לפחות אחרי עמלות, לא נוגע במדללים פעילים,
מזיז את העצירה למחיר הקנייה כשהרווח שווה לסיכון, וביעד מוכר 2/3 ומשאיר 1/3 כבונוס.
🛒 קנייה · ✅ מכירה ברווח · 🔻 מכירה בהפסד · ℹ️ הסבר על מכירה כבדה
👥 קריאה בקבוצת Elevate Trading (👀, כניסה או ציוץ), עם הרקורד של הכותב ובדיקות הבוט – והסוכן בודק אם לקנות (וירטואלי) באותם כללים

<b>סימנים בהתראות:</b>
🟢 חדשה חיובית · 🔴 חדשה שלילית · ⚪ ניטרלית · 📈 ווליום חריג · ⭐ מניה מהרשימה שלך

⏱️ הבוט בודק כל 5-15 דקות, ולכן גם התשובה לפקודה מגיעה תוך כמה דקות."""

DASH_TEXT = """📈 <b>מסך המסחר של הסוכן</b>
פוזיציות פתוחות עם גרף, יעד ועצירה · שווי התיק לאורך זמן · היסטוריית עסקאות · מניות במעקב.
מתעדכן כל כמה דקות. הקישור אישי שלך – אל תעביר אותו הלאה.
(יש גם כפתור קבוע ליד תיבת ההודעות.)"""

WELCOME ="👋 שלום! הבוט מחובר אליך, ומעכשיו הוא ישלח לך התראות.\n\n"

SAMPLE = """🧪 <b>הודעת ניסיון</b> – כך תיראה התראה:

🟢 <b>ABCD</b> · $0.0008
<b>החלפת שליטה</b> · ציון 8/10
Example Holdings Inc.
בעלי שליטה חדשים רכשו את מניות השליטה ומונה מנכ"ל חדש. החברה מודיעה על כוונה למיזוג עם חברה פרטית.
⚠️ אין עדיין פרטים על החברה הממוזגת.
📄 SEC 8-K (סעיפים 5.01, 5.02) · למקור · OTC Markets"""


class Defer(Exception):
    """The item waits for the next run (this run's AI budget is used up)."""


class Run:
    def __init__(self, st, dry):
        self.st, self.dry = st, dry
        self.start = time.time()
        self.sent = 0

    def notify(self, text, markup=None):
        if self.dry:
            print("\n" + "-" * 60 + "\n" + text, flush=True)
            self.sent += 1
            return True
        if not self.st["owner"]:
            return False
        try:
            telegram.send(self.st["owner"], text, markup)
        except Exception as e:
            log(f"Telegram send failed: {short_err(e)}")
            return False
        self.sent += 1
        return True


# ---------- Telegram commands ----------

def _tickers(args):
    out = []
    for a in args:
        a = a.strip().upper().lstrip("$")
        if TICKER_OK.match(a) and a not in out:
            out.append(a)
    return out


def list_text(st):
    if not st["watch"]:
        return "📋 הרשימה שלך ריקה. הוספה: <code>/add ABCD</code>"
    return f"📋 <b>הרשימה שלך</b> ({len(st['watch'])}):\n" + " · ".join(sorted(st["watch"]))


def status_text(st):
    lines = ["📊 <b>מצב הבוט</b>"]
    if st["last_run"]:
        lines.append(f"ריצה אחרונה: {il_time(st['last_run'])} (שעון ישראל)")
    lines.append(f"מניות ברשימה: {len(st['watch'])}")
    lines.append(f"התראות היום: {st['sent']['n']}")
    if st.get("journal"):
        lines.append(f"ביומן התראות: {len(st['journal'])} (פירוט: /journal)")
    if config.GEMINI_API_KEY:
        model = f" · {st['ai']['model']}" if st["ai"].get("model") else ""
        lines.append(f"שימוש ב-AI היום: {st['ai']['n']}/{config.AI_DAILY_LIMIT}{model}")
    lines += ["", "<b>מקורות:</b>"]
    for name in ("OTC Markets", "SEC", "FINRA", "PR Newswire", "Yahoo", "AI"):
        h = st["health"].get(name)
        if h:
            lines.append(f"✅ {name}" if not h.get("err") else f"❌ {name} – {esc(h['err'])}")
    if not config.GEMINI_API_KEY:
        lines.append("⚪ AI – לא הוגדר מפתח")
    return "\n".join(lines)


def command(st, text):
    parts = text.replace(",", " ").split()
    cmd, args = parts[0].lower().split("@")[0], parts[1:]
    if cmd in ("/add", "add", "הוסף"):
        syms = _tickers(args)
        if not syms:
            return "כתוב כך: <code>/add ABCD EFGH</code>"
        room = max(0, config.WATCHLIST_MAX - len(st["watch"]))
        added = [s for s in syms if s not in st["watch"]][:room]
        st["watch"] += added
        head = f"✅ נוספו: {', '.join(added)}" if added else "המניות כבר ברשימה (או שהרשימה מלאה)."
        return head + "\n\n" + list_text(st)
    if cmd in ("/remove", "/del", "/delete", "remove", "הסר", "מחק"):
        removed = [s for s in _tickers(args) if s in st["watch"]]
        st["watch"] = [s for s in st["watch"] if s not in removed]
        head = f"🗑️ הוסרו: {', '.join(removed)}" if removed else "המניות האלו לא ברשימה."
        return head + "\n\n" + list_text(st)
    if cmd in ("/list", "list", "רשימה"):
        return list_text(st)
    if cmd in ("/status", "status", "מצב", "סטטוס"):
        return status_text(st)
    if cmd in ("/expert", "expert", "דוחות"):
        return demotion_text(st)
    if cmd in ("/portfolio", "/pf", "portfolio", "תיק"):
        return trader.portfolio_text(st)
    if cmd in ("/trades", "trades", "עסקאות"):
        return trader.trades_text(st)
    if cmd in ("/schwab", "schwab", "שוואב"):
        return schwab_text(st)
    if cmd in ("/stop", "stop", "עצור"):
        trader.init(st)["paused"] = True
        return "⏸️ הסוכן לא יקנה מניות חדשות עד שתכתוב /go (המשך).\nמניות שכבר בידיו ממשיכות להיות מנוהלות (עצירה, יעד, דילול)."
    if cmd in ("/go", "go", "המשך"):
        trader.init(st)["paused"] = False
        return "▶️ הסוכן חזר לקנות."
    if cmd in ("/group", "group", "קבוצה"):
        return group.command(st, args)
    if cmd in ("/journal", "journal", "יומן"):
        return journal.summary_text(st)
    if cmd in ("/dashboard", "/screen", "dashboard", "מסך"):
        return DASH_TEXT, telegram.web_app_button("📈 מסך מסחר", state.dash_url())
    if cmd in ("/test", "test", "בדיקה"):
        return SAMPLE
    if cmd in ("/start", "/help", "help", "עזרה"):
        return HELP
    return "לא הבנתי 🙂\n\n" + HELP


def handle_commands(run):
    st = run.st
    if not config.TELEGRAM_TOKEN:
        return
    try:
        ups = telegram.updates(st["tg_offset"])
    except Exception as e:
        log(f"Telegram getUpdates failed: {short_err(e)}")
        return
    for u in ups:
        st["tg_offset"] = u["update_id"] + 1
        msg = u.get("message") or {}
        chat, text = msg.get("chat") or {}, (msg.get("text") or "").strip()
        if not text or chat.get("type") != "private":
            continue
        if st["owner"] is None and text.startswith("/start"):
            st["owner"] = chat["id"]
            log("owner registered")
            reply = WELCOME + HELP
        elif chat.get("id") != st["owner"]:
            continue
        else:
            reply = command(st, text)
        markup = None
        if isinstance(reply, tuple):
            reply, markup = reply
        try:
            telegram.send(chat["id"], reply, markup)
        except Exception as e:
            log(f"Telegram reply failed: {short_err(e)}")


def _login_button():
    return {"inline_keyboard": [[{"text": "🔑 התחברות ל-Schwab", "url": schwab.login_link()}]]}


def schwab_text(st):
    s = schwab.status(max_age=0)
    mode = "💵 כסף אמיתי" if config.TRADE_MODE == "live" else "🧪 כסף וירטואלי"
    if not s:
        return f"🏦 <b>Schwab</b>\nלא הצלחתי לבדוק את החיבור כרגע.\nמצב מסחר: {mode}"
    if not s.get("configured"):
        return (f"🏦 <b>Schwab</b>\nהחיבור עוד לא הוגדר – מחכים לאישור האפליקציה ב-developer.schwab.com.\n"
                f"מצב מסחר: {mode}")
    if s.get("connected"):
        left = s["days_left"]
        when = f"{left:.0f} ימים" if left >= 1.5 else f"{left * 24:.0f} שעות"
        return (f"🏦 <b>Schwab</b> ✅ מחובר\nהחיבור בתוקף עוד {when}. אפשר להתחבר מחדש כבר עכשיו כדי לאפס ל-7 ימים.\n"
                f"מצב מסחר: {mode}"), _login_button()
    return f"🏦 <b>Schwab</b> ❌ לא מחובר\nלחץ על הכפתור והיכנס עם הפרטים שלך ב-Schwab.\nמצב מסחר: {mode}", _login_button()


def schwab_check(run):
    """Weekly login reminder: Schwab ends the API login after 7 days."""
    st = run.st
    sw = st.setdefault("schwab", {})
    if not schwab.enabled() or time.time() - sw.get("chk", 0) < config.SCHWAB_CHECK_EVERY_MIN * 60:
        return
    sw["chk"] = time.time()
    s = schwab.status(max_age=0)
    if not s or not s.get("configured"):
        return
    day = str(et_now().date())
    if s.get("connected"):
        sw["was"] = True
        left = s["days_left"]
        if left <= config.SCHWAB_REMIND_DAYS_LEFT and sw.get("reminded") != day:
            hours = max(1, round(left * 24))
            text = (f"⏰ <b>תזכורת שבועית – Schwab</b>\nהחיבור של הבוט ל-Schwab יפוג בעוד כ-{hours} שעות.\n"
                    "לחץ על הכפתור והיכנס עם הפרטים שלך (דקה אחת) – כדי שהמסחר ימשיך.")
            if run.notify(text, _login_button()):
                sw["reminded"] = day
    elif sw.get("was") and sw.get("expired") != day:
        text = ("❌ <b>החיבור ל-Schwab פג</b>\n"
                + ("המסחר האמיתי מושהה עד שתתחבר. " if config.TRADE_MODE == "live" else "")
                + "לחץ על הכפתור והיכנס עם הפרטים שלך.")
        if run.notify(text, _login_button()):
            sw["expired"] = day


def menu_button(st):
    """Once: a 'trading screen' button next to the message box in the owner's chat."""
    if st.get("menu_v") == 2 or not (st["owner"] and config.TELEGRAM_TOKEN and config.STATE_KEY):
        return
    try:
        telegram.set_menu_button(st["owner"], "📈 מסך מסחר", state.dash_url())
        st["menu_v"] = 2
    except Exception as e:
        log(f"menu button failed: {short_err(e)}")


# ---------- Health of the data sources ----------

def set_health(st, name, err):
    h = st["health"].setdefault(name, {"ok": time.time(), "err": "", "warned": False})
    if err:
        h["err"] = err
    else:
        h["ok"], h["err"] = time.time(), ""


def health_warnings(run):
    for name, h in run.st["health"].items():
        down = time.time() - h.get("ok", 0)
        if h.get("err") and not h.get("warned") and down > config.SOURCE_DOWN_WARN_HOURS * 3600:
            if run.notify(f"⚠️ המקור <b>{name}</b> לא עובד כבר {int(down // 3600)} שעות ({esc(h['err'])}).\n"
                          "הבוט ממשיך לעבוד עם שאר המקורות."):
                h["warned"] = True
        elif not h.get("err") and h.get("warned"):
            if run.notify(f"✅ המקור <b>{name}</b> חזר לעבוד."):
                h["warned"] = False


# ---------- News items ----------

def collect(run):
    items = []
    last = run.st.setdefault("src_last", {})
    for name, mod in SOURCES:
        every = SOURCE_EVERY_SEC.get(name, 0)
        if every and time.time() - last.get(name, 0) < every:
            continue
        try:
            got = mod.fetch(run.st)
            items += got
            last[name] = time.time()
            problems = getattr(mod, "problems", None)   # some feeds of the source failed
            set_health(run.st, name, "; ".join(problems)[:120] if problems else None)
            log(f"{name}: {len(got)} items" + (f" (partial: {len(problems)} feeds failed)" if problems else ""))
        except Exception as e:
            set_health(run.st, name, short_err(e))
            log(f"{name}: FAILED ({short_err(e)})")
    return items


def ai_available(st):
    return (ai.usable() and st["ai"]["n"] < config.AI_DAILY_LIMIT
            and st["ai"].get("dead_day") != st["ai"]["day"])


def _watch_hits(syms, watch):
    """Tickers on the watchlist (a temporary 5th letter D after a reverse split still counts)."""
    return [s for s in syms if s in watch or (len(s) == 5 and s.endswith("D") and s[:-1] in watch)]


def _dil(st, syms):
    return dilution.summary(syms[0], st, str(et_now().date())) if syms else None


def _demo(st, syms):
    """Expert Market warning lines (only when the 180-day report window is close or a late notice was filed)."""
    return demotion.lines(demotion.info(syms[0], st, et_now().date())) if syms else []


def _journal_meta(it, syms, score, price):
    """Remember what the alerts journal needs if this alert is actually sent."""
    sym = syms[0] if syms else ""
    vol_x = None
    if sym:
        try:
            vol_x = market.volume_ratio(sym, et_now().date())
        except Exception:
            vol_x = None
    it["_meta"] = {"sym": sym, "src": it["src"], "score": score, "price": price,
                   "vol_x": vol_x, "title": it.get("title", ""), "id": it["id"]}


def evaluate(run, it):
    """Returns the alert text, or None when the item is not worth an alert."""
    st = run.st
    hit = _watch_hits(it["syms"], set(st["watch"]))
    rule = rules.classify(it)
    syms = hit or it["syms"]
    if not hit and not rule["candidate"]:
        # A plain headline can hide a big story: read the full release when the stock is in the price band.
        if it["src"] not in ("OTCM", "PRN") or not syms or it.get("tier_code") in HIGH_TIERS:
            return None
        if market.band(market.price(syms[:2])) != "in":
            return None
        ENRICH[it["src"]](it)
        rule = rules.classify(it)
        if not rule["candidate"]:
            return None
    if not hit and it["src"] == "OTCM" and syms:
        # OTC Markets files a release under every company it mentions: skip it when it is about another one.
        ENRICH["OTCM"](it)
        named = prnews.tickers_in(it["text"][:3000])
        if named and syms[0] not in named:
            return None
    price = market.price(syms[:2]) if syms else None
    band = market.band(price)
    if not hit and band == "below":
        return None          # under MIN_PRICE: outside the band on every path (watchlist still alerts)
    if not hit and band == "above" and rule["ps"] < 3:
        return None

    if it["src"] in TEMPLATED:
        strong = rule["ps"] >= 3 and (price or 0) <= config.EVENT_ABOVE_RANGE_MAX_PRICE
        if hit or band == "in" or strong:
            agent = ""
            if rule["pol"] > 0 and rule["ps"] >= 3 and syms:
                agent = (trader.on_news(st, syms[0], rules.fallback_score(rule), rule["label"], it, price)
                         if band == "in" else trader.skip_text(band))
            _journal_meta(it, syms, rules.fallback_score(rule), price)
            return action_message(it, rule, syms, price, bool(hit), _dil(st, syms), agent, _demo(st, syms))
        return None

    res = None
    if ai_available(st):
        if ai.calls >= config.AI_PER_RUN_LIMIT or time.time() - run.start > config.RUN_DEADLINE_SEC:
            raise Defer
        if it["src"] in ENRICH:
            ENRICH[it["src"]](it)
        it["shares"] = dilution.ai_text(_dil(st, syms))
        it["deal"] = deal.facts(it.get("full", ""), it.get("items", ()))
        if it["deal"]:
            it["shares"] += ("; " if it["shares"] else "") + "FROM THIS FILING: " + deal.ai_text(it["deal"])
        res = ai.analyze(it, price)
        if res:
            st["ai"]["n"] += 1
            st["ai"]["model"] = ai._model or ""
            if not syms and res["ticker"]:
                syms = [res["ticker"]]
                price = market.price(syms)
                band = market.band(price)
                if not hit and band == "below":
                    return None
        elif ai.all_quota_dead():
            st["ai"]["dead_day"] = st["ai"]["day"]

    if res:
        sentiment, score = res["sentiment"], res["score"]
    else:
        sentiment = {1: "positive", -1: "negative", 0: "neutral"}[rule["pol"]]
        score = rules.fallback_score(rule)
    if not hit:
        need = {"in": config.SCORE_IN_RANGE, "unknown": config.SCORE_UNKNOWN_PRICE,
                "above": config.SCORE_ABOVE_RANGE}[band]
        if sentiment != "positive" or score < need:
            return None
    if syms and deal.kind(it.get("deal")) == "merger_restricted":
        trader.on_deal(st, syms, it["deal"])
    agent = ""            # one line on what the paper agent does with strong good news (his request 29.10, ODRS)
    if syms and sentiment == "positive" and score >= config.TRADE_MIN_SCORE:
        if res and band == "in":
            agent = trader.on_news(st, syms[0], score, res["category_he"] or rule["label"], it, price)
        else:
            agent = trader.skip_text(band, ai=bool(res))
    _journal_meta(it, syms, score, price)
    return alert_message(it, rule, res, syms, price, bool(hit), sentiment, score, _dil(st, syms), agent,
                         _demo(st, syms))


def _head(icon, sym, price, hit):
    head = f"{icon} <b>{esc(sym) or 'טיקר לא ידוע'}</b>"
    if price:
        head += f" · ${fmt_price(price)}"
    if hit:
        head += " · ⭐ ברשימה שלך"
    return head


def _links(it, sym):
    links = f'<a href="{html.escape(it["url"])}">למקור</a>'
    otc_page = f"https://www.otcmarkets.com/stock/{sym}/overview"
    if sym and it["url"] != otc_page:
        links += f' · <a href="{otc_page}">OTC Markets</a>'
    return f"📄 {esc(it['src_label'])} · {links}"


def alert_message(it, rule, res, syms, price, hit, sentiment, score, dil=None, agent="", demo=()):
    sym = syms[0] if syms else ""
    lines = [_head(ICON[sentiment], sym, price, hit)]
    if hit and sentiment == "negative":
        lines.append("<b>⚠️ אזהרה – חדשה שלילית למניה שלך</b>")
    cat = (res and res["category_he"]) or rule["label"] or "חדשה"
    lines.append(f"<b>{esc(cat)}</b>" + (f" · ציון {score}/10" if res else ""))
    about = " · ".join(x for x in (it.get("company"), it.get("tier")) if x)
    if about:
        lines.append(esc(about))
    if res and res["summary_he"]:
        lines.append(esc(res["summary_he"]))
    else:
        if it["src"] != "SEC":
            lines.append(esc(it["title"]))
        if rule["labels"]:
            lines.append("זוהה: " + esc(" · ".join(rule["labels"][:3])))
    if res and res["risk_he"]:
        lines.append("⚠️ " + esc(res["risk_he"]))
    lines += deal.lines(it.get("deal"), (dil or {}).get("tso"))
    lines += dilution.lines(dil)
    lines += demo
    lines += market.liquidity_lines(*syms[:2])
    lines.append(_links(it, sym))
    if not res:
        lines.append("<i>(בלי AI – זיהוי לפי מילות מפתח)</i>")
    if agent:
        lines.append(agent)
    return "\n".join(lines)


def action_message(it, rule, syms, price, hit, dil=None, agent="", demo=()):
    """Fixed-format message for FINRA / OTC Markets events."""
    pol = rule["pol"]
    sym = syms[0] if syms else ""
    lines = [_head("🔴" if pol < 0 else "🟢" if pol > 0 else "⚪", sym, price, hit)]
    if hit and pol < 0:
        lines.append("<b>⚠️ אזהרה – שינוי שלילי במניה שלך</b>")
    lines.append(f"<b>{esc(rule['label'] or it.get('reason', ''))}</b>")
    if it.get("company"):
        lines.append(esc(it["company"]))
    if it.get("text"):
        lines.append(esc(it["text"]))
    lines += dilution.lines(dil)
    lines += demo
    lines += market.liquidity_lines(*syms[:2])
    lines.append(_links(it, sym))
    if agent:
        lines.append(agent)
    return "\n".join(lines)


def _title_key(it):
    """The same press release can arrive from PR Newswire and from OTC Markets."""
    if it["src"] not in ("PRN", "OTCM") or not it["syms"]:
        return None
    return "t:" + it["syms"][0] + ":" + re.sub(r"[^a-z0-9]", "", it["title"].lower())[:60]


def _mark_seen(st, it):
    now = time.time()
    st["seen"][it["id"]] = now
    tk = _title_key(it)
    if tk:
        st["seen"][tk] = now


def process(run, items):
    st = run.st
    new = sorted((it for it in items if it["id"] not in st["seen"]), key=lambda it: it["ts"])
    sources = {it["src"] for it in items}
    if not st["boot"] or (not st["owner"] and not run.dry):
        # First run (or nobody to send to yet): remember what exists, without flooding old news.
        for it in new:
            _mark_seen(st, it)
        st["boot"] = True
        st["warm"] = sorted(set(st["warm"]) | sources)
        log(f"warm-up: {len(new)} existing items marked as seen")
        return
    cold = sources - set(st["warm"])   # a source new to the bot: its existing items are not news
    log(f"new items: {len(new)}" + (f" (warm-up of {len(cold)} new sources)" if cold else ""))
    for it in new:
        tk = _title_key(it)
        if it["src"] in cold or (tk and tk in st["seen"]):
            _mark_seen(st, it)
            continue
        try:
            trader.on_item(st, it, rules.classify(it))
        except Exception as e:
            log(f"trader: item check failed: {short_err(e)}")
        try:
            text = evaluate(run, it)
        except Defer:
            continue
        except Exception as e:
            # A failed evaluation must not lose the item: leave it unseen so
            # the next run retries, but give up after a few attempts so one
            # poison item cannot loop forever.
            retry = st.setdefault("retry", {})
            attempts = retry.get(it["id"], 0) + 1
            if attempts < config.ITEM_MAX_ATTEMPTS:
                retry[it["id"]] = attempts
                log(f"item evaluation failed (attempt {attempts}), will retry: {short_err(e)}")
                continue
            retry.pop(it["id"], None)
            log(f"item dropped after {attempts} failed evaluations: {short_err(e)}")
            _mark_seen(st, it)
            continue
        st.get("retry", {}).pop(it["id"], None)
        if text and not run.notify(text):
            break  # Telegram is down: keep the rest for the next run
        if text:
            meta = it.get("_meta") or {}
            journal.record(st, meta.get("sym", ""), meta.get("src", it["src"]),
                           score=meta.get("score"), price=meta.get("price"),
                           vol_ratio=meta.get("vol_x"), title=meta.get("title", ""),
                           item_id=it["id"], kind="news")
        _mark_seen(st, it)
    st["warm"] = sorted(set(st["warm"]) | sources)


# ---------- Volume spikes ----------

def _market_open(now):
    mins = now.hour * 60 + now.minute
    return now.weekday() < 5 and 9 * 60 + 40 <= mins <= 16 * 60 + 15


def volume_check(run, force=False):
    """Watchlist: today's volume vs. the 20-day average."""
    st = run.st
    now = et_now()
    if not st["watch"]:
        return
    if not force:
        if not _market_open(now) or time.time() - st["vol_last"] < config.VOLUME_CHECK_EVERY_MIN * 60:
            return
    st["vol_last"] = time.time()
    today = now.date()
    st["vol"] = {s: d for s, d in st["vol"].items() if d == str(today)}
    for sym in st["watch"]:
        if sym in st["vol"]:
            continue
        sp = market.volume_spike(sym, today)
        if not sp:
            continue
        ratio = f"פי {sp['ratio']:.1f} מהממוצע" if sp["ratio"] else "בדרך כלל כמעט אין בה מסחר"
        chg = f" ({sp['chg']:+.1f}%)" if sp["chg"] is not None else ""
        text = (f"📈 <b>{sym}</b> · ⭐ ברשימה שלך\n<b>ווליום חריג</b>\n"
                f"{sp['vol']:,} מניות היום – {ratio} (ממוצע: {sp['avg']:,.0f})\n"
                f"מחיר: ${fmt_price(sp['price'])}{chg}\n"
                + "".join(x + "\n" for x in dilution.lines(_dil(st, [sym])))
                + f'<a href="https://www.otcmarkets.com/stock/{sym}/overview">OTC Markets</a>')
        if run.notify(text):
            st["vol"][sym] = str(today)
            journal.record(st, sym, "VOLUME", price=sp["price"], vol_ratio=sp["ratio"],
                           title="ווליום חריג (רשימה אישית)", kind="volume",
                           item_id=f"vol:{sym}:{today}")


def market_volume_check(run, force=False):
    """Whole market: the most active stocks in the price band, vs. their 20-day average."""
    st = run.st
    now = et_now()
    if not force and (not _market_open(now)
                      or time.time() - st["mvol_last"] < config.VOLUME_CHECK_EVERY_MIN * 60):
        return
    st["mvol_last"] = time.time()
    try:
        leaders = otcm.volume_leaders()
    except Exception as e:
        log(f"market volume: FAILED ({short_err(e)})")
        return
    today = now.date()
    cache = st["avgvol"] = {s: v for s, v in st["avgvol"].items() if v[0] == str(today)}
    watch = set(st["watch"])
    found = []
    for r in leaders:
        sym, p = (r.get("symbol") or "").upper(), r.get("price") or 0
        if not sym or sym in watch or "m:" + sym in st["vol"]:
            continue
        if not config.MIN_PRICE <= p <= config.MAX_PRICE or (r.get("dollarVolume") or 0) < config.VOLUME_MIN_DOLLARS_MARKET:
            continue
        avg = market.avg_volume(sym, today, cache)
        if avg is None:
            continue
        ratio = (r.get("shareVolume") or 0) / avg if avg > 0 else float("inf")
        if ratio >= config.VOLUME_SPIKE_X_MARKET:
            found.append((ratio, avg, r))
    found.sort(key=lambda x: -x[0])
    for ratio, avg, r in found[:config.MARKET_VOLUME_MAX_ALERTS]:
        sym = r["symbol"].upper()
        times = f"פי {ratio:.1f} מהממוצע" if ratio != float("inf") else "בדרך כלל כמעט אין בה מסחר"
        lines = [f"📈 <b>{sym}</b> · ${fmt_price(r['price'])} ({r.get('pctChange') or 0:+.1f}%)",
                 "<b>ווליום חריג בשוק</b>",
                 f"{int(r.get('shareVolume') or 0):,} מניות היום – {times} (ממוצע: {avg:,.0f})",
                 f"מחזור: ${r.get('dollarVolume') or 0:,.0f}" + (f" · {r['tierName']}" if r.get("tierName") else "")]
        if r.get("isCaveatEmptor"):
            lines.append("⚠️ המניה מסומנת Caveat Emptor (גולגולת)")
        lines += dilution.lines(_dil(st, [sym]))
        lines.append(f'<a href="https://www.otcmarkets.com/stock/{sym}/overview">OTC Markets</a>')
        if run.notify("\n".join(lines)):
            st["vol"]["m:" + sym] = str(today)
            journal.record(st, sym, "VOLUME_MARKET", price=r["price"],
                           vol_ratio=None if ratio == float("inf") else ratio,
                           title="ווליום חריג בשוק", kind="volume",
                           item_id=f"mvol:{sym}:{today}")


# ---------- Dilution (watchlist) ----------

def dilution_check(run, force=False):
    """Alerts when outstanding or authorized shares of a watchlist stock change (transfer-agent data)."""
    st = run.st
    if not st["watch"] or (not force and time.time() - st["dilw_last"] < config.DILUTION_WATCH_EVERY_MIN * 60):
        return
    st["dilw_last"] = time.time()
    st["tso"] = {s: v for s, v in st["tso"].items() if s in st["watch"]}
    for sym, kind, old, new, date, src in dilution.watch(st):
        up = new > old
        if kind == "tso":
            title, what = ("דילול חדש – נוספו מניות" if up else "מספר המניות ירד (ביטול מניות)"), "מספר המניות במחזור"
        else:
            title, what = ("הגדלת המניות המורשות" if up else "הקטנת המניות המורשות"), "מספר המניות המורשות"
        run.notify(f"{'🔴' if up else '🟢'} <b>{sym}</b> · ⭐ ברשימה שלך\n<b>{title}</b>\n"
                   f"{what} {'עלה' if up else 'ירד'} מ-{dilution.fmt(old)} ל-{dilution.fmt(new)} "
                   f"(שינוי של {abs(new - old) / old * 100:.1f}%)\n"
                   + ("לפי סוכן ההעברות (דרך OTC Markets)" if src == "OTC" else "לפי דוח של החברה ל-SEC")
                   + f", נכון ל-{date}\n"
                   f'<a href="https://www.otcmarkets.com/stock/{sym}/security">OTC Markets – מבנה המניות</a>')


# ---------- Expert Market risk (watchlist) ----------

def demotion_check(run, force=False):
    """Once a day: warn when a watchlist stock gets close to losing its quote for stale SEC reports."""
    st = run.st
    today = et_now().date()
    if not st["watch"] or (not force and st.get("demo_day") == str(today)):
        return
    st["demo_day"] = str(today)
    for sym, d in demotion.watch(st, today):
        run.notify(f"⏳ <b>{sym}</b> · ⭐ ברשימה שלך\n<b>סכנת ירידה ל-Expert Market</b>\n"
                   + "\n".join(demotion.lines(d, always=True))
                   + f'\n<a href="https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK={sym}'
                   '&type=10-&dateb=&owner=include&count=40">הדוחות ב-SEC</a>')


def demotion_text(st):
    """/expert: days left for every watchlist stock."""
    if not st["watch"]:
        return list_text(st)
    today = et_now().date()
    rows, unknown = [], []
    for sym in st["watch"]:
        d = demotion.info(sym, st, today)
        if d:
            rows.append((d["days"], f"{'🚫' if d['days'] < 0 else '⚠️' if d['days'] <= config.DEMOTION_SHOW_DAYS else '✅'} "
                                    f"<b>{sym}</b> – {d['days']} ימים" + (" · הודיעה על איחור" if d["late"] else "")))
        else:
            unknown.append(sym)
    out = ["⏳ <b>ימים עד סכנת Expert Market</b> (180 יום מסוף התקופה של הדוח האחרון ל-SEC)"]
    out += [r for _, r in sorted(rows)]
    if unknown:
        out.append("\nלא נבדקו (לא מדווחות ל-SEC): " + " · ".join(sorted(unknown)))
    return "\n".join(out)


# ---------- Main ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="print alerts instead of sending them")
    ap.add_argument("--all", action="store_true", help="treat every collected item as new (testing)")
    ap.add_argument("--watch", default="", help="comma-separated watchlist to use (testing)")
    ap.add_argument("--force-vol", action="store_true", help="run the volume check now (testing)")
    ap.add_argument("--loop", type=int, default=0,
                    help="keep polling every POLL_EVERY_SEC for this many seconds (US news hours)")
    args = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    if config.IN_CLOUD and not (config.STATE_KEY and config.TELEGRAM_TOKEN):
        log("Secrets are not set yet (run SETUP.bat). Nothing to do.")
        return

    st = state.load()
    state.prune(st)
    if args.watch:
        st["watch"] = _tickers(args.watch.split(","))
    if args.all:
        st["seen"], st["boot"] = {}, True
        st["warm"] = ["FINRA", "OTCCA", "OTCM", "PRN", "SEC"]
    if st["boot"] and not st["warm"]:
        st["warm"] = ["FINRA", "PRN", "SEC"]   # sources that existed before per-source warm-up
    start = time.time()
    while True:
        tick = time.time()
        cycle(st, args)
        if time.time() - start + config.POLL_EVERY_SEC > args.loop:
            break
        time.sleep(max(0.0, config.POLL_EVERY_SEC - (time.time() - tick)))


def cycle(st, args):
    """One check of all sources (the state is saved at the end)."""
    run = Run(st, args.dry)
    day = str(et_now().date())
    if st["ai"]["day"] != day:
        st["ai"].update(day=day, n=0)
    if st["sent"]["day"] != day:
        st["sent"] = {"day": day, "n": 0}

    items = []
    try:
        handle_commands(run)
        inbox.apply(run, _tickers)
        menu_button(st)
        items = collect(run)
        process(run, items)
        try:
            journal.update(st, lambda sym: market.price([sym]))
        except Exception as e:
            log(f"journal update failed: {short_err(e)}")
        volume_check(run, force=args.force_vol)
        market_volume_check(run, force=args.force_vol)
        dilution_check(run, force=args.force_vol)
        try:
            demotion_check(run, force=args.force_vol)
        except Exception as e:
            log(f"expert check failed: {short_err(e)}")
        try:
            schwab_check(run)
        except Exception as e:
            log(f"schwab check failed: {short_err(e)}")
        try:
            radar.scan(run)
        except Exception as e:
            log(f"radar: FAILED ({short_err(e)})")
        try:
            trader.cycle(run)
        except Exception as e:
            log(f"trader: FAILED ({short_err(e)})")
        try:
            atm_trader.cycle(run)
        except Exception as e:
            log(f"atm: FAILED ({short_err(e)})")
        try:
            group.cycle(run)
        except Exception as e:
            log(f"group: FAILED ({short_err(e)})")
        try:
            xfeed.cycle(run)
        except Exception as e:
            log(f"x: FAILED ({short_err(e)})")
        try:
            xchan.cycle(run)
        except Exception as e:
            log(f"xchan: FAILED ({short_err(e)})")
        if market.stats["ok"] or market.stats["fail"]:
            set_health(st, "Yahoo", None if market.stats["ok"] else market.stats["err"])
        if config.GEMINI_API_KEY:   # a one-off timeout is not an outage; only a bad key / used-up quota is
            set_health(st, "AI", ai.last_error if ai.broken() and not ai.calls else None)
        health_warnings(run)
    finally:
        st["last_run"] = time.time()
        st["runs"] += 1
        st["sent"]["n"] += run.sent
        state.save(st)
        try:
            state.save_dash(trader.dashboard(st))
        except Exception as e:
            log(f"dashboard save failed: {short_err(e)}")
        try:
            journal_export.write_encrypted_export(st)   # encrypted; syncs to the tracker app
        except Exception as e:
            log(f"journal export failed: {short_err(e)}")
    log(f"done: {len(items)} items, {run.sent} alerts, {ai.calls} AI calls, {time.time() - run.start:.0f}s")


if __name__ == "__main__":
    main()
