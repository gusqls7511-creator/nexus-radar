import os
import sqlite3
import requests
import yfinance as yf
from datetime import datetime
from collections import defaultdict

DB_PATH = "nexus_radar.db"
FEEDBACK_FILE = "learning_context.txt"
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")


def send_telegram(msg: str):
    if not BOT_TOKEN or not CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
        requests.post(url, json={"chat_id": CHAT_ID, "text": msg}, timeout=10)
    except Exception as e:
        print(f"[LEARNER] 텔레그램 발송 실패: {e}")


def _fetch_past_picks() -> list[dict]:
    """nexus_radar.db에서 과거 추천 기록 자동 로드 (테이블 구조 자동 감지)"""
    if not os.path.exists(DB_PATH):
        return []

    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]

    records = []
    for tbl in tables:
        cur.execute(f"PRAGMA table_info({tbl})")
        cols = [c[1] for c in cur.fetchall()]
        if "ticker" in cols:
            price_col = next((c for c in ["entry_price", "price", "buy_band_high"] if c in cols), None)
            type_col = next((c for c in ["radar_type", "track"] if c in cols), None)
            score_col = next((c for c in ["ai_score", "score"] if c in cols), None)
            if not price_col:
                continue

            sel_cols = ["ticker", price_col]
            if type_col:
                sel_cols.append(type_col)
            if score_col:
                sel_cols.append(score_col)

            cur.execute(f"SELECT {', '.join(sel_cols)} FROM {tbl} ORDER BY rowid DESC LIMIT 40")
            for row in cur.fetchall():
                try:
                    entry = float(row[1])
                    if entry <= 0:
                        continue
                    records.append({
                        "ticker": str(row[0]).upper(),
                        "entry": entry,
                        "radar_type": str(row[2]) if type_col else "UNKNOWN",
                        "score": int(row[3]) if (score_col and len(row) > 3 and row[3]) else 0,
                    })
                except Exception:
                    continue
            if records:
                break

    conn.close()
    return records


def run_learning_cycle() -> str:
    """과거 추천 종목 성적 자동 채점 -> AI 피드백 오답노트 생성 + 텔레그램 리포트 발송"""
    picks = _fetch_past_picks()
    if not picks:
        msg = "아직 채점할 과거 추천 데이터가 부족합니다. (초기 학습 대기 중)"
        with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
            f.write(msg)
        print(f"[LEARNER] {msg}")
        return msg

    # 중복 티커는 가장 최근 기록 기준
    unique = {}
    for p in picks:
        if p["ticker"] not in unique:
            unique[p["ticker"]] = p

    tickers = list(unique.keys())
    results = []

    for sym in tickers:
        try:
            hist = yf.Ticker(sym).history(period="5d", interval="1d")
            if hist is None or hist.empty:
                continue
            curr = float(hist["Close"].iloc[-1])
            entry = unique[sym]["entry"]
            ret_pct = round(((curr - entry) / entry) * 100, 2)
            results.append({**unique[sym], "curr": round(curr, 2), "ret_pct": ret_pct})
        except Exception:
            continue

    if not results:
        return ""

    wins = [r for r in results if r["ret_pct"] >= 3.0]
    losses = [r for r in results if r["ret_pct"] <= -3.0]
    win_rate = round(len(wins) / len(results) * 100, 1)
    avg_ret = round(sum(r["ret_pct"] for r in results) / len(results), 2)

    wins.sort(key=lambda x: x["ret_pct"], reverse=True)
    losses.sort(key=lambda x: x["ret_pct"])

    top_wins = ", ".join([f"{w['ticker']}({w['ret_pct']:+.1f}%)" for w in wins[:3]]) or "없음"
    top_losses = ", ".join([f"{l['ticker']}({l['ret_pct']:+.1f}%)" for l in losses[:3]]) or "없음"

    # 트랙별 평균 수익률 집계
    track_map = defaultdict(list)
    for r in results:
        track_map[r["radar_type"]].append(r["ret_pct"])

    track_lines = []
    for t_name, rets in track_map.items():
        t_avg = sum(rets) / len(rets)
        track_lines.append(f"  • {t_name}: {t_avg:+.2f}% ({len(rets)}종목)")
    track_summary = "\n".join(track_lines)

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # 1. AI 오답노트 저장용
    summary = (
        f"[최근 자가학습 성적표 - {now_str}]\n"
        f"- 추적 종목: {len(results)}개 | 승률(+3%↑): {win_rate}% | 평균수익률: {avg_ret:+.2f}%\n"
        f"- 수익 TOP 3: {top_wins}\n"
        f"- 손실 TOP 3: {top_losses}\n"
        f"- AI 지침: 손실 TOP에 해당하는 패턴/트랙은 의심파(Bear)가 더 엄격하게 감점할 것."
    )

    with open(FEEDBACK_FILE, "w", encoding="utf-8") as f:
        f.write(summary)

    # 2. 텔레그램 브리핑 발송
    tg_msg = (
        f"📊 [NEXUS 자가학습 성적표]\n"
        f"기준: {now_str} (최근 {len(results)}종목)\n\n"
        f"• 승률 (+3%↑): {win_rate}%\n"
        f"• 평균 수익률: {avg_ret:+.2f}%\n\n"
        f"🏆 수익 TOP 3: {top_wins}\n"
        f"💀 손실 TOP 3: {top_losses}\n\n"
        f"📌 트랙별 성과:\n{track_summary}\n\n"
        f"🧠 오답노트가 AI 분석 엔진에 자동 반영되었습니다."
    )
    send_telegram(tg_msg)

    print(f"[LEARNER] 학습 완료 및 텔레그램 발송:\n{summary}")
    return summary


if __name__ == "__main__":
    run_learning_cycle()
