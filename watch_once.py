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

def check_watchlist():
    if not os.path.exists("watchlist.txt"):
        print("watchlist.txt 파일이 없습니다.")
        return

    with open("watchlist.txt", "r", encoding="utf-8") as f:
        tickers = [line.strip().upper() for line in f if line.strip()]

    if not tickers:
        print("감시할 종목이 없습니다.")
        return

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

            # 조건: 5분봉 VWAP 상향 돌파 + 평균 대비 거래량 2.5배 이상 급증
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
            print(f"[{ticker}] 체크 오류: {e}")

    if alerts:
        header = "🚨 [NEXUS 실시간 감시 알림]\n\n"
        send_telegram(header + "\n\n".join(alerts))
        print(f"알림 발송 완료: {len(alerts)}건")
    else:
        print("특이 시그널 없음 (정상 감시 완료)")

if __name__ == "__main__":
    check_watchlist()
