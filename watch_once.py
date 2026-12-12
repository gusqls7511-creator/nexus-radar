import os
import requests
import yfinance as yf
import pandas as pd

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")

def send_telegram(msg):
    if not BOT_TOKEN or not CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": msg}, timeout=10)

def check_my_stocks():
    if not os.path.exists("my_stocks.txt"):
        return []

    alerts = []
    with open("my_stocks.txt", "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]

    for line in lines:
        try:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 4:
                continue
            ticker = parts[0].upper()
            buy_price = float(parts[1])
            stop_loss = float(parts[2])
            take_profit = float(parts[3])

            df = yf.download(ticker, period="1d", interval="5m", progress=False)
            if df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            price = float(df.iloc[-1]["Close"])
            pnl_pct = ((price - buy_price) / buy_price) * 100

            if price <= stop_loss:
                alerts.append(
                    f"🔴 [손절선 이탈 긴급] {ticker}\n"
                    f"• 현재가: ${price:.2f} (수익률: {pnl_pct:+.2f}%)\n"
                    f"• 매수가: ${buy_price:.2f} / 설정 손절가: ${stop_loss:.2f}\n"
                    f"• 조치: 리스크 관리(손절) 즉시 확인 필요"
                )
            elif price >= take_profit:
                alerts.append(
                    f"🟢 [익절 목표 도달] {ticker}\n"
                    f"• 현재가: ${price:.2f} (수익률: {pnl_pct:+.2f}%)\n"
                    f"• 매수가: ${buy_price:.2f} / 설정 익절가: ${take_profit:.2f}\n"
                    f"• 조치: 분할 익절 또는 트레일링 스탑 검토"
                )
        except Exception as e:
            print(f"[보유종목 {line}] 체크 오류: {e}")

    return alerts

def check_watchlist():
    if not os.path.exists("watchlist.txt"):
        return []

    with open("watchlist.txt", "r", encoding="utf-8") as f:
        tickers = [line.strip().upper() for line in f if line.strip()]

    alerts = []
    for ticker in tickers:
        try:
            df = yf.download(ticker, period="1d", interval="5m", progress=False)
            if df.empty or len(df) < 5:
                continue

            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            df["VWAP"] = (df["Close"] * df["Volume"]).cumsum() / df["Volume"].cumsum()
            last = df.iloc[-1]
            prev = df.iloc[-2]
            avg_vol = df["Volume"].iloc[:-1].mean()

            price = float(last["Close"])
            vwap = float(last["VWAP"])
            vol_ratio = float(last["Volume"]) / avg_vol if avg_vol > 0 else 0

            vwap_break = (float(prev["Close"]) <= float(prev["VWAP"])) and (price > vwap)
            vol_surge = vol_ratio >= 2.5

            if vwap_break or (price > vwap and vol_surge):
                alerts.append(
                    f"⚡ [{ticker}] 실시간 포착\n"
                    f"• 현재가: ${price:.2f} (VWAP: ${vwap:.2f})\n"
                    f"• 거래량: 평균 대비 {vol_ratio:.1f}배\n"
                    f"• 시그널: {'VWAP 돌파' if vwap_break else 'VWAP 위 거래량 폭발'}"
                )
        except Exception as e:
            print(f"[워치리스트 {ticker}] 체크 오류: {e}")

    return alerts

if __name__ == "__main__":
    stock_alerts = check_my_stocks()
    watch_alerts = check_watchlist()

    if stock_alerts:
        send_telegram("🚨 [NEXUS 보유종목 손절/익절 알림]\n\n" + "\n\n".join(stock_alerts))
        print(f"보유종목 알림 발송: {len(stock_alerts)}건")

    if watch_alerts:
        send_telegram("📡 [NEXUS 실시간 감시 알림]\n\n" + "\n\n".join(watch_alerts))
        print(f"워치리스트 알림 발송: {len(watch_alerts)}건")

    if not stock_alerts and not watch_alerts:
        print("특이 시그널 없음 (보유종목 & 워치리스트 정상 감시 완료)")
