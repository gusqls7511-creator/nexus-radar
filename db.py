import sqlite3
from datetime import datetime, timedelta
import yfinance as yf

DB_PATH = "nexus_radar.db"

def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS signals (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        scan_date TEXT NOT NULL,
        ticker TEXT NOT NULL,
        radar_type TEXT NOT NULL,       -- RADAR1_SWING / RADAR2_EVENT
        entry_price REAL NOT NULL,
        stop_price REAL,
        target_price REAL,
        ai_score INTEGER,
        grade TEXT,
        sec_tags TEXT,
        rationale TEXT,
        mfe_pct REAL DEFAULT 0.0,       -- 추천 후 최대 상승률 (%)
        mae_pct REAL DEFAULT 0.0,       -- 추천 후 최대 하락률 (%)
        status TEXT DEFAULT 'TRACKING', -- TRACKING / HIT_TARGET / HIT_STOP / CLOSED
        UNIQUE(scan_date, ticker)
    )
    """)
    conn.commit()
    conn.close()

def save_signal(sig: dict):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    INSERT OR REPLACE INTO signals
    (scan_date, ticker, radar_type, entry_price, stop_price, target_price, ai_score, grade, sec_tags, rationale)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        sig["scan_date"], sig["ticker"], sig["radar_type"], sig["entry_price"],
        sig["stop_price"], sig["target_price"], sig["ai_score"], sig["grade"],
        sig["sec_tags"], sig["rationale"]
    ))
    conn.commit()
    conn.close()

def update_performance():
    """최근 14일 내 추천된 종목들의 실제 MFE/MAE 성적을 자동 업데이트"""
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cutoff = (datetime.now() - timedelta(days=15)).strftime("%Y-%m-%d")
    rows = cur.execute("""
        SELECT id, scan_date, ticker, entry_price, stop_price, target_price
        FROM signals WHERE status = 'TRACKING' AND scan_date >= ?
    """, (cutoff,)).fetchall()

    for row_id, scan_date, ticker, entry, stop_p, target_p in rows:
        try:
            df = yf.download(ticker, start=scan_date, progress=False, auto_adjust=True)
            if df.empty or len(df) < 2:
                continue
            # 추천 다음 날부터의 고가/저가 추적
            after = df.iloc[1:]
            max_high = float(after["High"].max().iloc[0] if hasattr(after["High"].max(), "iloc") else after["High"].max())
            min_low = float(after["Low"].min().iloc[0] if hasattr(after["Low"].min(), "iloc") else after["Low"].min())

            mfe = round(((max_high - entry) / entry) * 100, 2)
            mae = round(((min_low - entry) / entry) * 100, 2)

            status = "TRACKING"
            if stop_p and min_low <= stop_p:
                status = "HIT_STOP"
            elif target_p and max_high >= target_p:
                status = "HIT_TARGET"
            elif len(after) >= 10:
                status = "CLOSED"

            cur.execute(
                "UPDATE signals SET mfe_pct=?, mae_pct=?, status=? WHERE id=?",
                (mfe, mae, status, row_id)
            )
        except Exception:
            continue

    conn.commit()
    conn.close()