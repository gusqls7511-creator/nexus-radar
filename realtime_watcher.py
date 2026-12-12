import os
import time
import logging
import pandas as pd
import yfinance as yf
from datetime import datetime
from dotenv import load_dotenv
from sec_edgar import fetch_google_news_rss, TOXIC_NEWS_KEYWORDS
from ai_analyst import send_telegram

load_dotenv()
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

WATCHLIST_FILE = "watchlist.txt"
CHECK_INTERVAL_SEC = 300  # 5분마다 감시
ALERTED_CACHE = set()     # 중복 알림 방지


def load_watchlist() -> list[str]:
    """watchlist.txt에서 감시 종목 로드 (없으면 기본 샘플 생성)"""
    if not os.path.exists(WATCHLIST_FILE):
        with open(WATCHLIST_FILE, "w", encoding="utf-8") as f:
            f.write("GVH\nJBS\nDDI\nPMTS\n")
    with open(WATCHLIST_FILE, "r", encoding="utf-8") as f:
        tickers = [line.strip().upper() for line in f if line.strip() and not line.startswith("#")]
    return list(dict.fromkeys(tickers))


def check_intraday_vwap_surge(ticker: str) -> dict | None:
    """프리마켓/정규장/야간장 포함 5분봉 VWAP 돌파 + 거래량 3배 폭발 감지"""
    try:
        df = yf.Ticker(ticker).history(period="1d", interval="5m", prepost=True)
        if df is None or len(df) < 10:
            return None

        close = df["Close"]
        vol = df["Volume"]
        vwap = (close * vol).cumsum() / (vol.cumsum() + 1e-9)

        curr_price = float(close.iloc[-1])
        prev_price = float(close.iloc[-2])
        curr_vwap = float(vwap.iloc[-1])
        curr_vol = float(vol.iloc[-1])
        avg_vol = float(vol.iloc[-10:-1].mean())

        vol_ratio = curr_vol / (avg_vol + 1e-9)
        bar_chg = ((curr_price - prev_price) / prev_price) * 100 if prev_price > 0 else 0

        # VWAP 상향 돌파(또는 지지) + 5분 거래량 3배 이상 + 5분 등락률 +2% 이상
        if curr_price > curr_vwap and vol_ratio >= 3.0 and bar_chg >= 2.0:
            return {
                "price": round(curr_price, 3),
                "vwap": round(curr_vwap, 3),
                "vol_ratio": round(vol_ratio, 1),
                "bar_chg": round(bar_chg, 2),
            }
    except Exception:
        pass
    return None


def check_emergency_offering(ticker: str) -> str | None:
    """구글 뉴스 RSS에서 오퍼링/병합/상폐 긴급 악재 감지"""
    headlines = fetch_google_news_rss(ticker, max_items=3)
    for h in headlines:
        hl = h.lower()
        for kw in TOXIC_NEWS_KEYWORDS:
            if kw in hl:
                return f"[{kw}] {h}"
    return None


def run_watcher_loop():
    print(f"=== [NEXUS 24H 실시간 감시기 가동] (주기: {CHECK_INTERVAL_SEC}초) ===")
    send_telegram("🟢 <b>[NEXUS 24H 실시간 감시기 가동]</b>\n5분봉 VWAP 급등 및 오퍼링 긴급 탈출 감시를 시작합니다.")

    while True:
        now_str = datetime.now().strftime("%H:%M")
        tickers = load_watchlist()
        print(f"[{now_str}] 감시 중 ({len(tickers)}종목): {', '.join(tickers)}")

        for sym in tickers:
            # 1) 오퍼링/병합 긴급 탈출 체크
            toxic_news = check_emergency_offering(sym)
            if toxic_news:
                key = f"TOXIC_{sym}_{datetime.now().strftime('%Y%m%d')}"
                if key not in ALERTED_CACHE:
                    ALERTED_CACHE.add(key)
                    send_telegram(
                        f"🚨 <b>[긴급 탈출 경보: {sym}]</b>\n"
                        f"유상증자/병합/상폐 위험 뉴스 감지!\n• {toxic_news}"
                    )
                    print(f"  [🚨 긴급알람] {sym}: {toxic_news}")

            # 2) 5분봉 VWAP 돌파 + 거래량 폭발 체크
            surge = check_intraday_vwap_surge(sym)
            if surge:
                key = f"SURGE_{sym}_{datetime.now().strftime('%Y%m%d_%H')}"
                if key not in ALERTED_CACHE:
                    ALERTED_CACHE.add(key)
                    send_telegram(
                        f"⚡ <b>[실시간 초입 점화: {sym}]</b>\n"
                        f"• 현재가: <b>${surge['price']}</b> (5분 {surge['bar_chg']:+.2f}%)\n"
                        f"• VWAP(${surge['vwap']}) 상향 돌파 + 5분 거래량 <b>{surge['vol_ratio']}배</b> 폭발"
                    )
                    print(f"  [⚡ 점화감지] {sym}: ${surge['price']} (거래량 {surge['vol_ratio']}배)")

        time.sleep(CHECK_INTERVAL_SEC)


if __name__ == "__main__":
    run_watcher_loop()