"""สแกนหาหุ้นที่เพิ่งเข้า Stage 2 (ทั้งตลาดและรายชื่อของคุณ) แล้วส่งสรุปไป Telegram"""
import io
import os
import re
import urllib.parse
import urllib.request

import pandas as pd
import yfinance as yf

FLAT_PCT = float(os.environ.get("FLAT_PCT", "1.0"))      # ให้ตรงกับแถบ "MA แบน" ในแอป
WEEKS_BACK = int(os.environ.get("WEEKS_BACK", "1"))       # 1 = เพิ่งเข้าในสัปดาห์ล่าสุด
UNIVERSE = [u.strip() for u in os.environ.get("UNIVERSE", "500").split(",") if u.strip()]
MAX_LINES = 25

SKIP_HEADERS = {"TICKER", "SYMBOL", "STOCK", "หุ้น", "ชื่อหุ้น", "รายชื่อหุ้น"}
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")
SP500_CSV = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
WIKI = "https://en.wikipedia.org/wiki/List_of_S%26P_{}_companies"


# ---------- รายชื่อหุ้น ----------
def sheet_csv_url(url):
    url = url.strip()
    if "output=csv" in url or "format=csv" in url:
        return url
    m = re.search(r"/spreadsheets/d/([\w-]+)", url)
    if not m:
        return None
    gid = re.search(r"gid=(\d+)", url)
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv&gid={gid.group(1) if gid else 0}"


def tickers_from_sheet(url):
    csv_url = sheet_csv_url(url)
    if not csv_url:
        raise ValueError("ลิงก์ไม่ใช่ Google Sheets")
    df = pd.read_csv(csv_url, header=None, dtype=str, on_bad_lines="skip")
    values = [str(v).strip().upper() for v in df.iloc[:, 0].dropna()]
    tickers = [v for v in values if v not in SKIP_HEADERS and TICKER_RE.match(v)]
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        raise ValueError("ไม่พบชื่อหุ้นในชีต")
    return tickers


def clean_symbols(values):
    out = []
    for v in values:
        v = str(v).strip().upper().replace(".", "-")  # Yahoo ใช้ BRK-B
        if TICKER_RE.match(v):
            out.append(v)
    return list(dict.fromkeys(out))


def wiki_symbols(page):
    req = urllib.request.Request(WIKI.format(page), headers={"User-Agent": "Mozilla/5.0"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
    for table in pd.read_html(io.StringIO(html)):
        for col in ("Symbol", "Ticker symbol", "Ticker"):
            if col in table.columns:
                return clean_symbols(table[col])
    raise ValueError("ไม่พบตารางรายชื่อหุ้น")


def index_symbols(page):
    if page == "500":
        try:
            return clean_symbols(pd.read_csv(SP500_CSV)["Symbol"])
        except Exception:
            pass
    return wiki_symbols(page)


def my_tickers(notes):
    url = os.environ.get("SHEET_URL", "").strip()
    if url:
        try:
            return tickers_from_sheet(url)
        except Exception:
            notes.append("อ่าน Google Sheets ไม่ได้ ใช้ watchlist.txt แทน")
    try:
        with open("watchlist.txt", encoding="utf-8") as f:
            return [t.strip().upper() for t in f.read().replace("\n", ",").split(",") if t.strip()]
    except FileNotFoundError:
        return []


# ---------- ราคาและ Stage ----------
def weekly_batch(tickers):
    raw = yf.download(list(tickers), period="5y", interval="1wk", auto_adjust=True,
                      group_by="ticker", threads=True, progress=False)
    out = {}
    if raw is None or raw.empty:
        return out
    for t in tickers:
        try:
            df = raw[t] if isinstance(raw.columns, pd.MultiIndex) else raw
            df = df[["Close", "Volume"]].dropna(subset=["Close"])
        except Exception:
            continue
        df.index = pd.to_datetime(df.index)
        if df.index.tz is not None:
            df.index = df.index.tz_localize(None)
        df.index = df.index.normalize()
        df = df[df.index + pd.Timedelta(days=5) <= pd.Timestamp.now()]  # ตัดสัปดาห์ที่ยังไม่จบ
        if len(df) >= 35:
            out[t] = df
    return out


def stages_from_close(close):
    ma = close.rolling(30).mean()
    slope = ma.pct_change(4, fill_method=None) * 100
    out, trend = [], None
    for c, m, s in zip(close, ma, slope):
        if pd.isna(s):
            out.append(None)
            continue
        if s > FLAT_PCT:
            trend = "up"
        elif s < -FLAT_PCT:
            trend = "down"
        if s > FLAT_PCT and c > m:
            out.append(2)
        elif s < -FLAT_PCT and c < m:
            out.append(4)
        else:
            out.append({"up": 3, "down": 1}.get(trend))
    return out


def scan(tickers, bench):
    rows, missing = [], 0
    for i in range(0, len(tickers), 100):
        chunk = tickers[i:i + 100]
        data = weekly_batch(chunk)
        missing += len(chunk) - len(data)
        for t, df in data.items():
            st = stages_from_close(df["Close"])
            if st[-1] != 2:
                continue
            weeks = 0
            for v in reversed(st):
                if v != 2:
                    break
                weeks += 1
            prev = st[-weeks - 1] if weeks < len(st) else None
            if weeks > WEEKS_BACK or prev not in (1, 3, 4):
                continue
            avg_vol = df["Volume"].iloc[-11:-1].mean()
            ratio = df["Close"] / bench["Close"].reindex(df.index, method="ffill")
            rs = (ratio / ratio.rolling(52).mean() - 1).iloc[-1] * 100
            rows.append({
                "t": t, "prev": prev,
                "vol": float(df["Volume"].iloc[-1] / avg_vol) if avg_vol else None,
                "rs": None if pd.isna(rs) else float(rs),
            })
    return rows, missing


# ---------- ข้อความ ----------
def fmt(r):
    vol = f"Vol {r['vol']:.1f}x" if r["vol"] is not None else "Vol -"
    rs = f"RS {r['rs']:+.0f}" if r["rs"] is not None else "RS -"
    return f"{r['t']} (จาก Stage {r['prev']}, {vol}, {rs})"


def section(title, rows):
    rows = sorted(rows, key=lambda r: r["vol"] if r["vol"] is not None else -1, reverse=True)
    if not rows:
        return f"{title}: ไม่มี"
    lines = [f"{title} ({len(rows)} ตัว):"] + [fmt(r) for r in rows[:MAX_LINES]]
    if len(rows) > MAX_LINES:
        lines.append(f"...และอีก {len(rows) - MAX_LINES} ตัว (ดูทั้งหมดในแอป)")
    return "\n".join(lines)


def send(text):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage"
    while text:  # Telegram รับได้ครั้งละไม่เกิน 4096 ตัวอักษร
        part, text = text[:4000], text[4000:]
        data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": part}).encode()
        urllib.request.urlopen(url, data=data, timeout=30)


def main():
    notes = []
    mine = my_tickers(notes)
    market = []
    for page in UNIVERSE:
        try:
            market += index_symbols(page)
        except Exception:
            notes.append(f"โหลดรายชื่อ S&P {page} ไม่ได้")
    tickers = list(dict.fromkeys(mine + market))
    if not tickers:
        raise SystemExit("ไม่มีรายชื่อหุ้นให้สแกน")

    bench = weekly_batch(["SPY"]).get("SPY")
    if bench is None:
        raise RuntimeError("โหลดดัชนีอ้างอิง SPY ไม่ได้")
    rows, missing = scan(tickers, bench)

    mine_set = set(mine)
    mine_rows = [r for r in rows if r["t"] in mine_set]
    market_rows = [r for r in rows if r["t"] not in mine_set]
    head = f"สรุปหุ้นที่เพิ่งเข้า Stage 2 (สัปดาห์ล่าสุดที่จบแล้ว) สแกน {len(tickers)} ตัว"
    parts = [head, section("⭐ ในรายชื่อของคุณ", mine_rows)]
    if market:
        parts.append(section("📈 จากทั้งตลาด", market_rows))
    if missing:
        parts.append(f"โหลดข้อมูลไม่ได้/ข้อมูลน้อย {missing} ตัว")
    parts += notes
    msg = "\n\n".join(parts)
    send(msg)
    print(msg)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        try:
            send(f"สแกนล้มเหลว: {type(e).__name__}: {e}")
        except Exception:
            pass
        raise
