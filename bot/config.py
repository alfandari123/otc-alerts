"""Settings for the OTC alerts bot. Tune the numbers here."""
import os

# --- Market-wide scan: price band (USD) ---
MIN_PRICE = 0.0001
MAX_PRICE = 0.01

# --- AI score (1-10) needed for a market-wide alert ---
SCORE_IN_RANGE = 7        # price inside the band
SCORE_UNKNOWN_PRICE = 8   # price could not be fetched
SCORE_ABOVE_RANGE = 9     # price above the band -> only very strong news
EVENT_ABOVE_RANGE_MAX_PRICE = 0.10   # strong events (e.g. Caveat Emptor removed) above the band, up to this price

# --- AI (Google Gemini, free tier). First model that works is used. ---
GEMINI_MODELS = [            # each model has its own free daily quota
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-latest",
]
AI_DAILY_LIMIT = 400      # stay under the free daily quota
AI_PER_RUN_LIMIT = 25     # keep each run short; the rest waits for the next run
RUN_DEADLINE_SEC = 300    # stop starting new AI work after this many seconds
POLL_EVERY_SEC = 60       # in US news hours the bot checks every minute (see run.yml)

# --- Volume spikes (watchlist only) ---
VOLUME_SPIKE_X = 5            # today's volume vs. the 20-day average
VOLUME_MIN_DOLLARS = 1000     # ignore spikes smaller than this (price x volume)
VOLUME_CHECK_EVERY_MIN = 15

# --- Volume spikes, whole market (most active stocks in the price band) ---
VOLUME_SPIKE_X_MARKET = 10
VOLUME_MIN_DOLLARS_MARKET = 5000
MARKET_VOLUME_MAX_ALERTS = 5    # per check

# --- Dilution (share counts from OTC Markets' transfer-agent feed) ---
DILUTION_WARN_3M = 0.10       # warn when shares grew 10%+ in 3 months
DILUTION_WARN_6M = 0.25       # ... or 25%+ in 6 months
AUTH_USED_WARN = 0.85         # warn when 85%+ of the authorized shares are already issued
DILUTION_ALERT_MIN = 0.005    # watchlist alert when outstanding/authorized shares change by 0.5%+
DILUTION_WATCH_EVERY_MIN = 180
DEMOTION_SHOW_DAYS = 30        # alerts get an Expert Market line when the 180-day report window ends this soon

# --- Paper trading agent (virtual money, bot/trader.py) ---
TRADE_ON = True
TRADE_START_CASH = 5000.0
TRADE_FEE = 6.95              # Schwab online commission per OTC (non-NMS) order, per its April 2026 pricing guide
# FINRA Trading Activity Fee on every SALE (2026: $0.000195/share, max $9.79; none when the price is under the
# per-share rate, i.e. trips at $0.0001). Course group: "Schwab ~$7 a side plus a FINRA fee on the sale".
FINRA_TAF_PER_SHARE = 0.000195
FINRA_TAF_MAX = 9.79


def sell_fee(shares, price):
    """Commission + FINRA fee for one sale."""
    taf = 0.0 if price < FINRA_TAF_PER_SHARE else min(FINRA_TAF_MAX, shares * FINRA_TAF_PER_SHARE)
    return round(TRADE_FEE + taf, 2)


TRADE_POSITION_PCT = 0.05     # default size = 5% of the portfolio ...
TRADE_SIZE_BY_SCORE = {7: 0.05, 8: 0.07, 9: 0.10, 10: 0.10}   # ... stronger news = bigger
TRADE_TRIPS_FACTOR = 0.6      # trips ($0.000X): one tick is 10-100%, so smaller
TRADE_MAX_POSITION_PCT = 0.10
TRADE_MAX_POSITIONS = 5
TRADE_MIN_SCORE = 7           # AI score of the news needed for a buy
TRADE_MIN_DOLLARS = 150       # smaller buys are eaten by the fees
TRADE_RR = 3.0                # gain must be 3x the loss, after the spread and the fees
TRADE_MAX_RISK = 0.35         # stop no more than 35% below the buy price
TRADE_MAX_TARGET = 2.0        # skip when 1:3 needs more than +200%
TRADE_MAX_SPREAD = 0.25      # skip when the real ask is 25%+ above the bid (only known with Schwab quotes)
TRADE_L2_SECONDS = 3.0       # Level 2: listen to Schwab's stream this long per stock
TRADE_L2_LEVELS = 3           # buyers counted in the first 3 bid levels ...
TRADE_L2_BID_SHARE = 0.5      # ... we buy at most half of them (so they can take our shares back)
TRADE_L2_WALL_X = 5           # seller wall: an ask 5x the usual size ...
TRADE_L2_WALL_VS_US = 3       # ... and 3x our own position, before the target -> no buy
TRADE_L2_HOLE = 0.25          # a gap of 25%+ between two buyer levels = a hole (BDPT: 0.0040 -> 0.0023)
TRADE_L2_RISK_X = 1.3         # the stop would really fill 30%+ worse than planned -> buy less / skip
TRADE_L2_NEAR = 0.15          # buyers within 15% under the stop count as "near the stop"
# Market makers that usually dilute (course table "טבלת עושי שוק", Sean Toizer): first on the sellers' side =
# active dilution -> no buy; further up the asks = dilution exists but is not active now -> half size.
MM_DILUTERS = {"MAXM", "GLED", "CFGN", "PAUL", "JANE", "BBAR", "BLAS", "ALPS", "STXG", "AEXG", "VNDM", "VFIN"}
# "Both ways" MMs (course) that the group saw diluting most in practice (CDEL, OTCN: HALB, RDAR, VHAI...):
# assume dilution until proven otherwise -> first on the ask = half size (like a diluter further up)
MM_SUSPECT = {"CDEL", "OTCN"}
# Ticker suffixes (5-letter tickers): Q bankruptcy, D fresh reverse split, F foreign (Schwab often ~$50 a trade),
# Y ADR. The course avoids all 5-letter tickers (fees, liquidity) -> the agent does not buy them.
TICKER_SUFFIX = {"Q": "פשיטת רגל (סיומת Q)", "D": "ספליט הפוך טרי (סיומת D)",
                 "F": "מניה זרה (סיומת F) – עמלה של עד ~50$ לעסקה", "Y": "ADR (סיומת Y) – עמלות משתנות"}
TRADE_AUTH_JUMP = 0.20        # authorized shares up 20%+ in ~6 months = more dilution coming (course: FUNR 10B->200B)
TRADE_L2_DILUTER_LEVELS = 3   # sellers' price levels checked for a known diluter
TRADE_MAX_CHASE = 0.60        # do not buy after the stock already rose 60%+ from the pre-news price
TRADE_MAX_OFF_LOW = 2.0       # ... nor when the pre-news price is already 2x its 20-day low (course: no buy after
                              # +100% off the bottom; data 25.10: such news days fell ~20% in the next 4 days)
TRADE_DUMP_FROM_HIGH = 0.30   # do not buy when the price already fell 30% from the day's high
TRADE_CONFIRM_BARS = 5        # price must be higher than 5 trading minutes ago
TRADE_VOL_CONFIRM_X = 1.0     # today's volume must already reach the 20-day average
TRADE_MAX_VOL_SHARE = 0.02    # our buy <= 2% of today's volume (so we can get out)
TRADE_EXIT_LIQ_SHARE = 0.10   # at the end of the day hold at most 10% of the day's volume
TRADE_WINDOW_MIN = 120        # look for an entry up to 2 hours after the news (or after the open)
TRADE_ENTRY_FROM = 9 * 60 + 35     # New York time, minutes after midnight
TRADE_ENTRY_UNTIL = 15 * 60 + 30
TRADE_EOD_MIN = 15 * 60 + 50       # end-of-day checks
TRADE_OPEN_CALM_MIN = 15          # first 15 minutes: dips under the stop must CLOSE under it; review at 9:45
TRADE_TRAIL_AFTER_R = 2.0     # after +2R the stop trails 1R below the high
TRADE_TAKE_PART = 2 / 3       # at the target sell 2/3, keep 1/3 as a bonus (only when no dilution danger)
TRADE_RUNNER_LOCK_R = 2.0     # the bonus part's stop is at least +2R (profit locked)
TRADE_RUNNER_TRAIL_R = 1.5    # ... and trails 1.5R below the high
TRADE_STALE_DAYS = 5          # a stock standing still this long may be swapped for much stronger news
TRADE_ROTATE_SCORE = 9
TRADE_MAX_DAYS = 30           # calendar days; standing still is normal, but not forever
TRADE_DIL_FLAG_DAYS = 14      # an offering / convertible note filed in the last 14 days blocks buying
TRADE_AUTH_USED_MAX = 0.95    # 95%+ of authorized shares issued = dilution coming
TRADE_TSO_CHECK_MIN = 60      # re-check share count of held stocks every hour
TRADE_DUMP_BARS = 10          # heavy selling: last 10 minutes ...
TRADE_DUMP_VOL_X = 3.0        # ... with 3x the normal volume ...
TRADE_DUMP_DROP = 0.15        # ... and a drop of 15%+  -> investigate why
TRADE_WALL_BARS = 30          # seller wall: in the last 30 bars ...
TRADE_WALL_TOUCHES = 8        # ... the same high touched 8+ times ...
TRADE_WALL_VOL_X = 2.0        # ... on 2x the normal volume, without a break
TRADE_EQ_EVERY_MIN = 15       # portfolio value history for the trading screen

# --- "ATM stocks" strategy (bot/atm_trader.py, virtual money; off in live mode for now) ---
ATM_ON = True
ATM_BUDGET_PCT = 0.40         # at most 40% of the portfolio in ATM stocks (20% left no room for bigger good-ATM buys)
ATM_MAX_POS = 5
ATM_MAX_TRADE = 500.0
ATM_MIN_TRADE = 25.0
ATM_MIN_GAIN = 20.0           # skip a round whose profit at the ceiling after both fees is under $20
# A "good ATM" (his request 24.10): the pattern repeated many times and no dilution signs -> a bigger buy.
# Backtest 24.10 (177 sub-penny tickers, 1y): 4+ swings & 5+ touches won 142/152 rounds vs ~half for the rest;
# the size limit that matters is the share of daily volume (2% kept buys ~$120), so good ATMs get 5% of it.
ATM_GOOD_SWINGS = 4
ATM_GOOD_TOUCHES = 5          # floor AND ceiling touches
ATM_GOOD_MAX_CHG6 = 0.05      # with share-count data: under 5% more shares in 6 months
ATM_GOOD_VOL_SHARE = 0.05     # vs TRADE_MAX_VOL_SHARE (2%) for the rest
ATM_GOOD_MAX_TRADE = 1500.0
ATM_QUEUE_X = 3               # sub-penny queue: filled after 3x our size traded at our price (or it went through)
ATM_SELL_UNDER_TICKS = 1      # the sell waits 1 tick under the ceiling (course; 1y backtest: +20% P&L, 6 vs 15 days)
ATM_NEWS_TRAIL = 0.25         # fresh news at the ceiling: no sale there, trailing stop 25% under the high
ATM_ADD_ON = True             # one seller dumped under the floor (no dilution): buy once more, cheaper
ATM_HEAVY_X = 2               # a day closing under the floor on 2x volume counts as a break day; 2 in a row = out
ATM_MAX_DAYS = 30             # was 90; 3.11 review: RWAX/ATDS/GPFT stuck at the floor (1y backtest held ~6 days)
ATM_BONUS_PCT = 0.20          # his rule 4.11: at the ceiling with breakout potential keep 20% for a breakout
ATM_BONUS_VOL_X = 2           # "breakout potential" = today's volume >= 2x the 20-day average when the ceiling fills
ATM_COOLDOWN_DAYS = 30        # after a dilution / broken-floor exit, leave the stock alone
ATM_SCAN_EVERY_H = 20         # the scan runs outside market hours, about once a day
ATM_SCAN_PAGES = 20           # 20 x 50 most active OTC stocks

# --- Radar for held stocks: Google News + SEC filings by company number (bot/radar.py) ---
RADAR_EVERY_MIN = 10

# --- Elevate Trading Telegram group (bot/group.py), read through Reuven's own Telegram account ---
GROUP_EVERY_SEC = 60          # check the group for new messages
GROUP_ALERT_MAX_AGE_MIN = 120 # after downtime, older calls are only scored, not alerted
GROUP_REALERT_H = 6           # one alert per ticker in 6 hours (more calls on it are still scored)
GROUP_SCORE_DAYS = 3          # a call is scored 3 days after it was posted (as in tools/group_backtest.py)
# Buys from group calls (his request 29.10): virtual money only, the same entry rules as a news buy (bot/trader.py)
GROUP_TRADE_ON = True
GROUP_TRADE_PCT = 0.05        # size like the weakest news buy
GROUP_TRADE_MAX_POS = 2       # at most 2 of the 5 places, so news buys keep room

# --- X (Twitter): posts of the accounts Sean Toizer follows (bot/xfeed.py), read through the bot's own X account ---
X_EVERY_SEC = 180             # X search allows ~50 searches / 15 min per account: 4 searches every 3 min
X_PER_QUERY = 20              # handles in one "from:a OR from:b" search (X caps the query length)
X_MAX_HANDLES = 80            # search only covers accounts the bot does not follow yet
X_ALERT_MIN_SCORE = 6         # AI score needed for an alert (an insider/company post or early info always alerts)
X_TRADE_MAX_PUMP = 5          # the agent ignores posts the AI rates as hype above this
X_AI_PER_HOUR = 30            # AI reads of posts per hour (the free Gemini quota also serves the news)
X_HOME_OP = "GjleyyGw4xvWe5tn8EQt9w/HomeLatestTimeline"   # X web op id of the Following feed (from his Chrome, 4.11)
XCHAN_EVERY_SEC = 60          # Telegram channel "X OTC Updates" (bot/xchan.py)
XCHAN_AI_PER_HOUR = 15        # its own AI budget, so it cannot use up the X feed's
XCHAN_COMPANY_MIN_SCORE = 5   # a company / insider post alerts from this AI score (something that can lift the stock)
XCHAN_VIP_MIN_SCORE = 4       # an account from Sean's list (bot/x_users.txt) alerts unless the AI rates it as noise
X_DILUTION_MIN = 6            # AI dilution hint: alert (company / Sean's list) and the agent never buys on it
XCHAN_LOW_QUIET_H = 2         # an account whose post about a stock was unimportant is not read again for 2 hours
X_FOLLOW_PER_DAY = 40         # the bot account follows Sean's accounts slowly (fast follows get accounts locked)
X_FOLLOW_GAP_SEC = 1200       # at least 20-40 min between two follows

# --- Housekeeping ---
WATCHLIST_MAX = 150
SEEN_TTL_DAYS = 10
ITEM_MAX_ATTEMPTS = 5     # a news item whose evaluation keeps failing is retried this many runs, then dropped
SOURCE_DOWN_WARN_HOURS = 3

# --- Secrets (GitHub Actions secrets; never commit them) ---
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "").strip()
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
STATE_KEY = os.environ.get("STATE_KEY", "").strip()
SEC_CONTACT = os.environ.get("SEC_CONTACT", "").strip()  # SEC requires a contact e-mail
TG_API_ID = os.environ.get("TG_API_ID", "").strip()        # Reuven's Telegram app (my.telegram.org) ...
TG_API_HASH = os.environ.get("TG_API_HASH", "").strip()
TG_SESSION = os.environ.get("TG_SESSION", "").strip()      # ... and login (full access to his account!)
X_COOKIES = os.environ.get("X_COOKIES", "").strip()        # "auth_token=...; ct0=..." of the bot's X account

IN_CLOUD = os.environ.get("GITHUB_ACTIONS") == "true"

# --- Charles Schwab (real trading, later). Login helper worker: schwab-worker/ ---
SCHWAB_WORKER = "https://otc-schwab.range-guard.workers.dev"
SCHWAB_BOT_KEY = os.environ.get("SCHWAB_BOT_KEY", "").strip()
SCHWAB_LOGIN_KEY = os.environ.get("SCHWAB_LOGIN_KEY", "").strip()
SCHWAB_REMIND_DAYS_LEFT = 1.0      # remind to log in when the 7-day login has 1 day left (once a day)
SCHWAB_CHECK_EVERY_MIN = 30
# "paper" = virtual money only. "live" = real orders at Schwab (Reuven switches it on, after the paper test).
TRADE_MODE = "paper"
TRADE_LIVE_MAX_CAPITAL = 5000.0    # the bot never uses more than this of the real account (he trades there too)
TRADE_LIVE_ORDER_MIN = 3           # an unfilled buy is cancelled after 3 minutes
TRADE_LIVE_SELL_RETRY_MIN = 2      # an unfilled sell is re-priced at the new bid every 2 minutes

DASH_PAGE = "https://alfandari123.github.io/otc-alerts/"   # the trading screen (GitHub Pages, docs/)

# Public key (X25519, base64 raw) for the encrypted journal export that syncs
# to the tracker app (bot/journal_export.py). Public by design: the matching
# private key lives only on the sync machine, never in this repo or secrets.
JOURNAL_EXPORT_PUBLIC_KEY = "fRGNGweHbdRCMTeaWMdHWzQhLbnHzTTRpxdeGDCnYlM="

SEC_UA = f"OTC-Alerts-Bot {SEC_CONTACT}"
BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
