"""ส่งแจ้งเตือนหุ้นที่เพิ่งเข้า Stage 2 ในสัปดาห์ล่าสุด ไปที่ Telegram"""
import os
import urllib.parse
import urllib.request

import pandas as pd
import yfinance as yf

FLAT_PCT = 1.0  # ให้ตรงกับค่าแถบ "MA แบน" ในแอป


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

url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage"
data = urllib.parse.urlencode({"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": msg}).encode()
urllib.request.urlopen(url, data=data, timeout=30)
print(msg)
