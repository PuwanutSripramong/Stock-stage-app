"""
แอปวิเคราะห์ Stage หุ้น (แนว Stan Weinstein)
ติดตั้ง: pip install streamlit yfinance plotly pandas
รัน:    streamlit run stage_app.py
"""
import io
import re
import urllib.request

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


# ---- สแกนตลาด (เริ่ม) ----
MODE_ONE = "วิเคราะห์รายตัว"
MODE_SCAN = "สแกนหา Stage 2 ใหม่"
SP500_CSV = "https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv"
WIKI = "https://en.wikipedia.org/wiki/List_of_S%26P_{}_companies"
UNIVERSES = ["S&P 500", "S&P 400 (กลาง)", "S&P 600 (เล็ก)"]
WIKI_PAGE = {"S&P 500": "500", "S&P 400 (กลาง)": "400", "S&P 600 (เล็ก)": "600"}
MAX_WEEKS = 4  # เก็บผลที่เพิ่งเข้า Stage 2 ภายใน 4 สัปดาห์ แล้วค่อยกรองตามที่เลือก


def clean_symbols(values):
    out = []
    for v in values:
        v = str(v).strip().upper().replace(".", "-")  # Yahoo ใช้ BRK-B ไม่ใช่ BRK.B
        if TICKER_RE.match(v):
            out.append(v)
    return list(dict.fromkeys(out))


def wiki_symbols(page):
    req = urllib.request.Request(
        WIKI.format(page), headers={"User-Agent": "Mozilla/5.0"}
    )
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8")
    for table in pd.read_html(io.StringIO(html)):
        for col in ("Symbol", "Ticker symbol", "Ticker"):
            if col in table.columns:
                return clean_symbols(table[col])
    raise ValueError("ไม่พบตารางรายชื่อหุ้น")


@st.cache_data(ttl=86400, show_spinner=False)
def index_symbols(name):
    if name == "S&P 500":
        try:
            return clean_symbols(pd.read_csv(SP500_CSV)["Symbol"])
        except Exception:
            pass
    return wiki_symbols(WIKI_PAGE[name])


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def weekly_batch(tickers):
    """โหลดราคารายสัปดาห์หลายตัวพร้อมกัน คืน {หุ้น: DataFrame[Close, Volume]}"""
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


def stages_from_close(close, flat_pct):
    ma = close.rolling(30).mean()
    slope = ma.pct_change(4, fill_method=None) * 100
    out, trend = [], None
    for c, m, s in zip(close, ma, slope):
        if pd.isna(s):
            out.append(None)
            continue
        if s > flat_pct:
            trend = "up"
        elif s < -flat_pct:
            trend = "down"
        if s > flat_pct and c > m:
            out.append(2)
        elif s < -flat_pct and c < m:
            out.append(4)
        else:
            out.append({"up": 3, "down": 1}.get(trend))
    return pd.Series(out, index=close.index), ma


def scan_market(tickers, bench, flat_pct, progress=None):
    rows, missing = [], 0
    chunks = [tickers[i:i + 100] for i in range(0, len(tickers), 100)]
    for n, chunk in enumerate(chunks, 1):
        data = weekly_batch(tuple(chunk))
        missing += len(chunk) - len(data)
        for t, df in data.items():
            stages, ma = stages_from_close(df["Close"], flat_pct)
            weeks, prev = streak(stages)
            if stages.iloc[-1] != 2 or weeks > MAX_WEEKS or prev not in STAGES:
                continue
            avg_vol = df["Volume"].iloc[-11:-1].mean()
            ratio = df["Close"] / bench["Close"].reindex(df.index, method="ffill")
            rs = (ratio / ratio.rolling(52).mean() - 1).iloc[-1] * 100
            rows.append({
                "หุ้น": t,
                "สัปดาห์": weeks,
                "มาจาก Stage": int(prev),
                "ราคา": round(float(df["Close"].iloc[-1]), 2),
                "ห่างจาก MA30 (%)": round(float((df["Close"].iloc[-1] / ma.iloc[-1] - 1) * 100), 1),
                "Volume (เท่า)": round(float(df["Volume"].iloc[-1] / avg_vol), 2) if avg_vol else None,
                "RS": None if pd.isna(rs) else round(float(rs), 1),
            })
        if progress:
            progress(n / len(chunks))
    return rows, missing


def send_to_analyze(names):
    st.session_state.tickers_text = ", ".join(names)
    st.session_state.mode = MODE_ONE


def scan_page():
    st.subheader("สแกนหาหุ้นที่เพิ่งเข้า Stage 2")
    picked = st.multiselect("ตลาดที่สแกน", UNIVERSES, default=["S&P 500"])
    weeks_back = st.slider("เพิ่งเข้าภายในกี่สัปดาห์ล่าสุด (1 = สัปดาห์แรก)", 1, MAX_WEEKS, 1)
    flat = st.slider("เกณฑ์ว่าเส้น MA แบน (±% ใน 4 สัปดาห์)", 0.2, 3.0, 1.0, 0.1, key="flat_pct")
    mine = st.checkbox("รวมรายชื่อของฉัน (จากช่องชื่อหุ้น/ชีต) เผื่อหุ้นนอกดัชนี")
    only_rs = st.checkbox("เฉพาะ RS มากกว่า 0 (แข็งกว่าดัชนี)")

    if st.button("เริ่มสแกน", type="primary"):
        tickers = []
        try:
            for name in picked:
                tickers += index_symbols(name)
        except Exception as e:
            st.error(f"โหลดรายชื่อหุ้นในดัชนีไม่ได้: {e}")
            return
        if mine:
            tickers += [t.strip().upper() for t in st.session_state.get("tickers_text", "").split(",") if t.strip()]
        tickers = list(dict.fromkeys(tickers))
        if not tickers:
            st.warning("ยังไม่ได้เลือกตลาดหรือรายชื่อหุ้น")
            return
        bench = load("SPY")
        if bench.empty:
            st.error("โหลดดัชนีอ้างอิง (SPY) ไม่ได้")
            return
        bar = st.progress(0, text=f"กำลังสแกน {len(tickers)} ตัว (ครั้งแรกอาจนาน 1-3 นาที)")
        rows, missing = scan_market(tickers, bench, flat, lambda x: bar.progress(x, text="กำลังสแกน..."))
        bar.empty()
        st.session_state.scan_result = {"rows": rows, "total": len(tickers), "missing": missing}

    res = st.session_state.get("scan_result")
    if not res:
        return
    rows = [r for r in res["rows"] if r["สัปดาห์"] <= weeks_back]
    if only_rs:
        rows = [r for r in rows if r["RS"] is not None and r["RS"] > 0]
    st.caption(f"สแกน {res['total']} ตัว โหลดข้อมูลไม่ได้/ข้อมูลน้อย {res['missing']} ตัว")
    if not rows:
        st.info("ไม่พบหุ้นที่เข้าเงื่อนไขในช่วงนี้")
        return
    df = pd.DataFrame(rows).sort_values("Volume (เท่า)", ascending=False, na_position="last")
    st.success(f"พบ {len(df)} ตัว (เรียงตาม Volume สูงสุดก่อน)")
    st.dataframe(df, hide_index=True, width="stretch")
    st.button("ส่ง 20 ตัวแรกไปดูกราฟ/วิเคราะห์รายตัว", on_click=send_to_analyze,
              args=(df["หุ้น"].head(20).tolist(),))
# ---- สแกนตลาด (จบ) ----


# ---- ทดสอบย้อนหลัง (เริ่ม) ----
MODE_BT = "ทดสอบย้อนหลัง"
HORIZONS = (1, 2, 4, 8)


def backtest_events(tickers, bench, flat_pct, progress=None):
    """หาทุกครั้งที่หุ้นเพิ่งเข้า Stage 2 แล้ววัดผลตอบแทน 1/2/4/8 สัปดาห์ถัดไป"""
    events = []
    bclose = bench["Close"]
    chunks = [tickers[i:i + 100] for i in range(0, len(tickers), 100)]
    for n, chunk in enumerate(chunks, 1):
        data = weekly_batch(tuple(chunk))
        for t, df in data.items():
            close = df["Close"]
            stages, _ = stages_from_close(close, flat_pct)
            volr = df["Volume"] / df["Volume"].shift(1).rolling(10).mean()
            bc = bclose.reindex(close.index, method="ffill")
            sv = stages.tolist()
            size = len(sv)
            for i in range(1, size):
                if sv[i] != 2 or sv[i - 1] not in (1, 3, 4):
                    continue
                ev = {
                    "หุ้น": t,
                    "วันที่": close.index[i],
                    "prev": int(sv[i - 1]),
                    "vol": None if pd.isna(volr.iloc[i]) else float(volr.iloc[i]),
                }
                for h in HORIZONS:
                    if i + h < size:
                        r = close.iloc[i + h] / close.iloc[i] - 1
                        b = bc.iloc[i + h] / bc.iloc[i] - 1
                        ev[f"r{h}"] = float(r) * 100
                        ev[f"x{h}"] = float(r - b) * 100 if pd.notna(b) else None
                events.append(ev)
        if progress:
            progress(n / len(chunks))
    return pd.DataFrame(events)


def filter_events(ev, h, min_vol):
    rc = f"r{h}"
    if ev is None or ev.empty or rc not in ev.columns:
        return pd.DataFrame()
    d = ev.dropna(subset=[rc])
    if min_vol > 0:
        d = d[d["vol"].fillna(0) >= min_vol]
    return d


def summarize_events(ev, h, min_vol):
    d = filter_events(ev, h, min_vol)
    if d.empty:
        return pd.DataFrame()
    rc, xc = f"r{h}", f"x{h}"
    groups = [("Stage 1 → 2", d[d["prev"] == 1]), ("Stage 3 → 2", d[d["prev"] == 3]),
              ("Stage 4 → 2", d[d["prev"] == 4]), ("ทั้งหมด", d)]
    rows = []
    for label, sub in groups:
        if sub.empty:
            continue
        rows.append({
            "กลุ่ม": label,
            "จำนวนครั้ง": len(sub),
            "ชนะ (%)": round(float((sub[rc] > 0).mean() * 100), 1),
            "เฉลี่ย (%)": round(float(sub[rc].mean()), 2),
            "มัธยฐาน (%)": round(float(sub[rc].median()), 2),
            "เทียบ SPY (%)": round(float(sub[xc].mean()), 2),
        })
    return pd.DataFrame(rows)


def yearly_table(ev, h, min_vol):
    d = filter_events(ev, h, min_vol)
    if d.empty:
        return pd.DataFrame()
    rc = f"r{h}"
    d = d.assign(ปี=pd.to_datetime(d["วันที่"]).dt.year)
    rows = []
    for year, g in d.groupby("ปี"):
        row = {"ปี": int(year)}
        for p, name in ((1, "1 → 2"), (3, "3 → 2")):
            s = g[g["prev"] == p][rc]
            row[name] = f"{s.mean():+.1f}% ({len(s)})" if len(s) else "-"
        rows.append(row)
    return pd.DataFrame(rows)


def backtest_page():
    st.subheader("ทดสอบย้อนหลัง: Stage 1→2 เทียบ Stage 3→2")
    picked = st.multiselect("ตลาดที่ทดสอบ", UNIVERSES, default=["S&P 500"], key="bt_universe")
    flat = st.slider("เกณฑ์ว่าเส้น MA แบน (±% ใน 4 สัปดาห์)", 0.2, 3.0, 1.0, 0.1, key="flat_pct")

    if st.button("เริ่มทดสอบ", type="primary"):
        tickers = []
        try:
            for name in picked:
                tickers += index_symbols(name)
        except Exception as e:
            st.error(f"โหลดรายชื่อหุ้นในดัชนีไม่ได้: {e}")
            return
        tickers = list(dict.fromkeys(tickers))
        if not tickers:
            st.warning("ยังไม่ได้เลือกตลาด")
            return
        bench = load("SPY")
        if bench.empty:
            st.error("โหลดดัชนีอ้างอิง (SPY) ไม่ได้")
            return
        bar = st.progress(0, text=f"กำลังทดสอบ {len(tickers)} ตัว (ครั้งแรกอาจนาน 1-3 นาที)")
        ev = backtest_events(tickers, bench, flat, lambda x: bar.progress(x, text="กำลังทดสอบ..."))
        bar.empty()
        st.session_state.bt_result = {"events": ev, "total": len(tickers)}

    res = st.session_state.get("bt_result")
    if not res:
        st.caption("ข้อมูลย้อนหลังราว 4 ปี นับจากเมื่อมีข้อมูลพอคำนวณเส้น MA30")
        return
    h = st.selectbox("ถือกี่สัปดาห์หลังสัญญาณ", HORIZONS, index=2, format_func=lambda x: f"{x} สัปดาห์")
    min_vol = st.slider("Volume ขั้นต่ำในสัปดาห์สัญญาณ (เท่าของค่าเฉลี่ย 10 สัปดาห์)", 0.0, 3.0, 0.0, 0.1)

    summary = summarize_events(res["events"], h, min_vol)
    if summary.empty:
        st.info("ไม่พบสัญญาณที่เข้าเงื่อนไข")
        return
    st.dataframe(summary, hide_index=True, width="stretch")
    st.caption("ชนะ = สัดส่วนที่ผลตอบแทนเป็นบวก / เทียบ SPY = ผลตอบแทนที่เกิน SPY ในช่วงเดียวกัน")
    st.markdown("**แยกตามปีของสัญญาณ** (ผลตอบแทนเฉลี่ย และจำนวนครั้งในวงเล็บ)")
    st.dataframe(yearly_table(res["events"], h, min_vol), hide_index=True, width="stretch")

    d = filter_events(res["events"], h, min_vol)
    top = int(pd.to_datetime(d["วันที่"]).value_counts().iloc[0])
    st.caption(f"ข้อควรระวัง: ใช้รายชื่อหุ้นในดัชนีปัจจุบัน (ละเลยหุ้นที่หลุดดัชนีไปแล้ว ทำให้ผลดูดีเกินจริง) "
               f"เข้าที่ราคาปิดสัปดาห์สัญญาณ ซึ่งในความจริงเข้าได้หลังจากนั้น ไม่รวมค่าธรรมเนียม "
               f"และสัญญาณกระจุกตัวพร้อมกัน (สัปดาห์ที่มากสุดมี {top} ตัว หรือ {top / len(d) * 100:.0f}% ของทั้งหมด) "
               f"จึงไม่เป็นอิสระต่อกัน ผลในอดีตไม่รับประกันอนาคต")
# ---- ทดสอบย้อนหลัง (จบ) ----


st.set_page_config(page_title="Stock Stage", layout="wide")
st.title("วิเคราะห์ Stage หุ้น")
mode = st.radio("โหมด", [MODE_ONE, MODE_SCAN, MODE_BT], horizontal=True, key="mode")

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

if mode == MODE_SCAN:
    scan_page()
    st.stop()

if mode == MODE_BT:
    backtest_page()
    st.stop()

text = st.text_input("ชื่อหุ้น (คั่นด้วย , / หุ้นไทยเติม .BK)", key="tickers_text")
bench_name = st.text_input("ดัชนีอ้างอิง (หุ้นไทยใช้ ^SET.BK)", "SPY")
flat_pct = st.slider("เกณฑ์ว่าเส้น MA แบน (±% ใน 4 สัปดาห์)", 0.2, 3.0, 1.0, 0.1, key="flat_pct")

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
