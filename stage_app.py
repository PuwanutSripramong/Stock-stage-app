"""
แอปวิเคราะห์ Stage หุ้น (แนว Stan Weinstein)
ติดตั้ง: pip install streamlit yfinance plotly pandas
รัน:    streamlit run stage_app.py
"""
import re

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import yfinance as yf
from plotly.subplots import make_subplots

STAGES = {1: "Stage 1 สร้างฐาน", 2: "Stage 2 ขาขึ้น",
          3: "Stage 3 ทำยอด", 4: "Stage 4 ขาลง"}


@st.cache_data(ttl=3600)
def load(ticker):
    """ราคารายสัปดาห์ (ปรับ split/ปันผลแล้ว) ตัดสัปดาห์ที่ยังไม่จบทิ้ง"""
    df = yf.Ticker(ticker).history(period="5y", interval="1wk")
    if df.empty:
        return df
    df.index = df.index.tz_localize(None).normalize()
    df = df.dropna(subset=["Close"])
    return df[df.index + pd.Timedelta(days=5) <= pd.Timestamp.now()]


def analyze(df, bench, flat_pct):
    df = df.copy()
    df["MA30"] = df["Close"].rolling(30).mean()
    slope = df["MA30"].pct_change(4) * 100  # % เปลี่ยนของ MA ใน 4 สัปดาห์

    stages, last_trend = [], None
    for close, ma, s in zip(df["Close"], df["MA30"], slope):
        if pd.isna(s):
            stages.append(None)
            continue
        if s > flat_pct:
            last_trend = "up"
        elif s < -flat_pct:
            last_trend = "down"

        if s > flat_pct and close > ma:
            stages.append(2)
        elif s < -flat_pct and close < ma:
            stages.append(4)
        elif last_trend == "up":
            stages.append(3)
        elif last_trend == "down":
            stages.append(1)
        else:
            stages.append(None)  # ข้อมูลยังไม่พอจะบอกแนวโน้มก่อนหน้า
    df["Stage"] = stages

    # Volume เทียบค่าเฉลี่ย 10 สัปดาห์ก่อนหน้า
    df["VolRatio"] = df["Volume"] / df["Volume"].shift(1).rolling(10).mean()

    # Relative Strength แบบ Mansfield: > 0 คือแข็งกว่าดัชนี
    ratio = df["Close"] / bench["Close"].reindex(df.index).ffill()
    df["RS"] = (ratio / ratio.rolling(52).mean() - 1) * 100
    return df


def streak(stages):
    """คืน (จำนวนสัปดาห์ติดต่อกันใน Stage ปัจจุบัน, Stage ก่อนหน้า)"""
    values = stages.tolist()
    weeks = 0
    for v in reversed(values):
        if v != values[-1]:
            break
        weeks += 1
    prev = values[-weeks - 1] if 0 < weeks < len(values) else None
    return weeks, prev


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


st.set_page_config(page_title="Stock Stage", layout="wide")
st.title("วิเคราะห์ Stage หุ้น")

try:
    default_url = st.secrets.get("SHEET_URL", "")
except Exception:
    default_url = ""

if "tickers_text" not in st.session_state:
    st.session_state.tickers_text = "MSFT, GOOGL"
    if default_url:  # เปิดแอปครั้งแรกแล้วโหลดจากชีตให้เลย
        try:
            st.session_state.tickers_text = ", ".join(tickers_from_sheet(default_url))
        except Exception:
            pass

with st.expander("ดึงรายชื่อหุ้นจาก Google Sheets"):
    sheet_url = st.text_input("ลิงก์ชีต", value=default_url, key="sheet_url")
    st.caption("ใส่ชื่อหุ้นในคอลัมน์ A และตั้งการแชร์เป็น 'ทุกคนที่มีลิงก์ ดูได้'")
    if st.button("โหลดรายชื่อจากชีต"):
        try:
            loaded = tickers_from_sheet(sheet_url)
            st.session_state.tickers_text = ", ".join(loaded)
            st.success(f"โหลดแล้ว {len(loaded)} ตัว")
        except Exception as e:
            st.error(f"โหลดไม่ได้: {e}")

text = st.text_input("ชื่อหุ้น (คั่นด้วย , / หุ้นไทยเติม .BK)", key="tickers_text")
bench_name = st.text_input("ดัชนีอ้างอิง (หุ้นไทยใช้ ^SET.BK)", "SPY")
flat_pct = st.slider("เกณฑ์ว่าเส้น MA แบน (±% ใน 4 สัปดาห์)", 0.2, 3.0, 1.0, 0.1)

tickers = list(dict.fromkeys(t.strip().upper() for t in text.split(",") if t.strip()))
if not tickers:
    st.stop()

bench = load(bench_name.strip().upper())
if bench.empty:
    st.error("โหลดดัชนีอ้างอิงไม่ได้")
    st.stop()

results, rows = {}, []
for t in tickers:
    try:
        raw = load(t)
        if len(raw) < 35:
            st.warning(f"{t}: ไม่พบข้อมูล หรือข้อมูลน้อยกว่า 35 สัปดาห์")
            continue
        df = analyze(raw, bench, flat_pct)
    except Exception as e:
        st.warning(f"{t}: โหลดไม่ได้ ({e})")
        continue
    results[t] = df
    last = df.iloc[-1]
    weeks, prev = streak(df["Stage"])
    known = last["Stage"] in STAGES
    changed = ""
    if known and prev in STAGES and weeks <= 2:  # เปลี่ยนภายใน 2 สัปดาห์ล่าสุด
        changed = f"ใหม่! จาก Stage {int(prev)}"
    rows.append({
        "หุ้น": t,
        "Stage": STAGES.get(last["Stage"], "ไม่ชัด"),
        "สัปดาห์": weeks if known else None,
        "เพิ่งเปลี่ยน": changed,
        "ราคา": round(last["Close"], 2),
        "ห่างจาก MA30 (%)": round((last["Close"] / last["MA30"] - 1) * 100, 1),
        "Volume (เท่า)": round(last["VolRatio"], 2),
        "RS": round(last["RS"], 1),
    })

if not rows:
    st.stop()

st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")

pick = st.selectbox("ดูกราฟ", list(results))
df = results[pick].tail(156)

fig = make_subplots(rows=3, cols=1, shared_xaxes=True,
                    row_heights=[0.6, 0.2, 0.2], vertical_spacing=0.04)
fig.add_trace(go.Candlestick(x=df.index, open=df["Open"], high=df["High"],
                             low=df["Low"], close=df["Close"], name="ราคา"), 1, 1)
fig.add_trace(go.Scatter(x=df.index, y=df["MA30"], name="MA 30W"), 1, 1)
fig.add_trace(go.Bar(x=df.index, y=df["Volume"], name="Volume"), 2, 1)
fig.add_trace(go.Scatter(x=df.index, y=df["RS"], name="RS"), 3, 1)
fig.add_hline(y=0, line_dash="dot", row=3, col=1)
fig.update_layout(height=700, xaxis_rangeslider_visible=False)
st.plotly_chart(fig, width="stretch")

st.caption("เป็นการจัดกลุ่มตามกฎอย่างง่าย ใช้ประกอบการตัดสินใจ ไม่ใช่คำแนะนำการลงทุน")
