"""ส่งแจ้งเตือนหุ้นที่เพิ่งเข้า Stage 2 ในสัปดาห์ล่าสุด ไปที่ Telegram"""
import os
import re
import urllib.parse
import urllib.request

import pandas as pd
import yfinance as yf

FLAT_PCT = 1.0  # ให้ตรงกับค่าแถบ "MA แบน" ในแอป


SKIP_HEADERS = {"TICKER", "SYMBOL", "STOCK", "หุ้น", "ชื่อหุ้น", "รายชื่อหุ้น"}
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,14}$")


def sheet_csv_url(url):
    """แปลงลิงก์ Google Sheets ให้เป็นลิงก์ดาวน์โหลด CSV"""
    url = url.strip()
    if "output=csv" in url or "format=csv" in url:
        return url
    m = re.search(r"/spreadsheets/d/([\w-]+)", url)
    if not m:
        return None
    gid = re.search(r"gid=(\d+)", url)
    return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv&gid={gid.group(1) if gid else 0}"


def tickers_from_sheet(url):
    """อ่านชื่อหุ้นจากคอลัมน์ A ของชีต (แถวหัวตารางจะถูกข้ามให้)"""
    csv_url = sheet_csv_url(url)
    if not csv_url:
        raise ValueError("ลิงก์ไม่ใช่ Google Sheets")
    df = pd.read_csv(csv_url, header=None, dtype=str, on_bad_lines="skip")
    values = [str(v).strip().upper() for v in df.iloc[:, 0].dropna()]
    tickers = [v for v in values if v not in SKIP_HEADERS and TICKER_RE.match(v)]
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        raise ValueError("ไม่พบชื่อหุ้น ตรวจว่าแชร์ชีตเป็น 'ทุกคนที่มีลิงก์ ดูได้' และใส่ชื่อหุ้นในคอลัมน์ A")
    return tickers


def stages_of(ticker):
    df = yf.Ticker(ticker).history(period="5y", interval="1wk")
    if df.empty:
        return []
    df.index = df.index.tz_localize(None).normalize()
    df = df.dropna(subset=["Close"])
    df = df[df.index + pd.Timedelta(days=5) <= pd.Timestamp.now()]
    ma = df["Close"].rolling(30).mean()
    slope = ma.pct_change(4) * 100

    out, trend = [], None
    for close, m, s in zip(df["Close"], ma, slope):
        if pd.isna(s):
            out.append(None)
            continue
        if s > FLAT_PCT:
            trend = "up"
        elif s < -FLAT_PCT:
            trend = "down"
        if s > FLAT_PCT and close > m:
            out.append(2)
        elif s < -FLAT_PCT and close < m:
            out.append(4)
        else:
            out.append({"up": 3, "down": 1}.get(trend))
    return out


notes = []
tickers = None
sheet_url = os.environ.get("SHEET_URL", "").strip()
if sheet_url:
    try:
        tickers = tickers_from_sheet(sheet_url)
    except Exception:
        notes.append("อ่าน Google Sheets ไม่ได้ ใช้ watchlist.txt แทน")
if tickers is None:
    with open("watchlist.txt", encoding="utf-8") as f:
        tickers = [t.strip().upper() for t in f.read().replace("\n", ",").split(",") if t.strip()]

new, failed = [], []
for t in tickers:
    try:
        st = stages_of(t)
    except Exception:
        st = []
    if len(st) < 2 or st[-1] is None:
        failed.append(t)
    elif st[-1] == 2 and st[-2] not in (2, None):
        new.append(f"{t} (จาก Stage {st[-2]})")

msg = "หุ้นเพิ่งเข้า Stage 2: " + (", ".join(new) if new else "ไม่มีในสัปดาห์นี้")
if failed:
    msg += "\nข้อมูลไม่พอ/โหลดไม่ได้: " + ", ".join(failed)
for n in notes:
    msg += "\n" + n

url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage"
data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": msg}).encode()
urllib.request.urlopen(url, data=data, timeout=30)
print(msg)
