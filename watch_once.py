import os
import json
import requests
import yfinance as yf
import pandas as pd
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone, timedelta

BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID")
STATE_FILE = "watch_state.json"

# 트레일링 스탑 설정: 수익률 +20% 돌파 시 가동, 고점 대비 -15% 하락 시 익절 경보
TRAIL_ACTIVATE_PCT = 20.0
TRAIL_DROP_PCT = 15.0

DANGER_KEYWORDS = [
    "public offering", "direct offering", "registered direct",
    "private placement", "secondary offering", "proposed offering",
    "pricing of", "at-the-market", "reverse stock split", "reverse split",
    "delisting", "bankruptcy", "chapter 11", "sec investigation"
]


def load_state():
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                state = json.load(f)
            if state.get("date") != today:
                # 날짜가 바뀌면 당일 중복 알림 기록만 초기화 (트레일링 고점은 유지!)
                state["date"] = today
                state["sent_alerts"] = []
            return state
        except Exception:
            pass
    return {"date": today, "peaks": {}, "sent_alerts": []}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def send_telegram(msg):
    if not BOT_TOKEN or not CHAT_ID:
        return
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": CHAT_ID, "text": msg}, timeout=10)


def check_my_stocks(state):
    if not os.path.exists("my_stocks.txt"):
        return [], []

    alerts = []
    my_tickers = []
    peaks = state.setdefault("peaks", {})
    sent = state.setdefault("sent_alerts", [])

    with open("my_stocks.txt", "r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]

    for line in lines:
        try:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 3:
                continue
            ticker = parts[0].upper()
            my_tickers.append(ticker)
            buy_price = float(parts[1])
            stop_loss = float(parts[2])

            # prepost=True: 프리마켓/애프터마켓 실시간 가격 포함
            df = yf.download(ticker, period="1d", interval="5m", prepost=True, progress=False)
            if df.empty:
                continue
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            price = float(df.iloc[-1]["Close"])
            pnl_pct = ((price - buy_price) / buy_price) * 100

            # 최고가 갱신 (트레일링 스탑 추적용)
            prev_peak = float(peaks.get(ticker, buy_price))
            peak = max(prev_peak, price)
            peaks[ticker] = round(peak, 4)

            peak_pnl_pct = ((peak - buy_price) / buy_price) * 100
            drop_from_peak_pct = ((peak - price) / peak) * 100 if peak > 0 else 0

            # 1. 칼손절 체크
            sl_key = f"SL_{ticker}"
            if price <= stop_loss and sl_key not in sent:
                alerts.append(
                    f"🔴 [손절선 이탈 긴급] {ticker}\n"
                    f"• 현재가: ${price:.2f} (수익률: {pnl_pct:+.2f}%)\n"
                    f"• 매수가: ${buy_price:.2f} / 설정 손절가: ${stop_loss:.2f}\n"
                    f"• 조치: 리스크 관리(칼손절) 즉시 확인"
                )
                sent.append(sl_key)

            # 2. 트레일링 스탑 체크 (+20% 이상 갔다가 고점 대비 -15% 꺾일 때만 익절 알림)
            ts_key = f"TS_{ticker}"
            if peak_pnl_pct >= TRAIL_ACTIVATE_PCT and drop_from_peak_pct >= TRAIL_DROP_PCT and ts_key not in sent:
                alerts.append(
                    f"🔥 [트레일링 스탑 익절 신호] {ticker}\n"
                    f"• 현재가: ${price:.2f} (수익률: {pnl_pct:+.2f}%)\n"
                    f"• 최고점: ${peak:.2f} (고점 대비 -{drop_from_peak_pct:.1f}% 하락)\n"
                    f"• 조치: 추세 꺾임 감지 — 수익 확정(익절) 권장"
                )
                sent.append(ts_key)

            # 3. 100% / 200% / 500% 돌파 축하 및 고점 경신 알림
            for milestone in (100, 200, 500, 1000):
                ms_key = f"MS_{ticker}_{milestone}"
                if pnl_pct >= milestone and ms_key not in sent:
                    alerts.append(
                        f"🚀 [{ticker} +{milestone}% 돌파!!]\n"
                        f"• 현재가: ${price:.2f} (수익률: {pnl_pct:+.1f}%)\n"
                        f"• 트레일링 스탑 가동 중 (고점 대비 -{TRAIL_DROP_PCT:.0f}% 이탈 전까지 홀딩)"
                    )
                    sent.append(ms_key)

        except Exception as e:
            print(f"[보유종목 {line}] 체크 오류: {e}")

    return alerts, my_tickers


def check_watchlist(state):
    if not os.path.exists("watchlist.txt"):
        return [], []

    sent = state.setdefault("sent_alerts", [])
    with open("watchlist.txt", "r", encoding="utf-8") as f:
        tickers = [line.strip().upper() for line in f if line.strip()]

    alerts = []
    for ticker in tickers:
        try:
            df = yf.download(ticker, period="1d", interval="5m", prepost=True, progress=False)
            if df.empty or len(df) < 5:
                continue

            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)

            vol_sum = df["Volume"].cumsum()
            if float(vol_sum.iloc[-1]) <= 0:
                continue

            df["VWAP"] = (df["Close"] * df["Volume"]).cumsum() / vol_sum
            last = df.iloc[-1]
            prev = df.iloc[-2]
            avg_vol = df["Volume"].iloc[:-1].mean()

            price = float(last["Close"])
            vwap = float(last["VWAP"])
            vol_ratio = float(last["Volume"]) / avg_vol if avg_vol > 0 else 0

            vwap_break = (float(prev["Close"]) <= float(prev["VWAP"])) and (price > vwap)
            vol_surge = vol_ratio >= 3.0

            wl_key = f"WL_{ticker}"
            if (vwap_break or (price > vwap and vol_surge)) and wl_key not in sent:
                alerts.append(
                    f"⚡ [{ticker}] 초입 급등 포착\n"
                    f"• 현재가: ${price:.2f} (VWAP: ${vwap:.2f})\n"
                    f"• 거래량: 평균 대비 {vol_ratio:.1f}배\n"
                    f"• 시그널: {'VWAP 상향 돌파' if vwap_break else 'VWAP 위 거래량 폭발'}"
                )
                sent.append(wl_key)
        except Exception as e:
            print(f"[워치리스트 {ticker}] 체크 오류: {e}")

    return alerts, tickers


def check_danger_news(tickers, state):
    alerts = []
    sent = state.setdefault("sent_alerts", [])
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=30)

    for ticker in set(tickers):
        try:
            url = f"https://news.google.com/rss/search?q={ticker}+stock&hl=en-US&gl=US&ceid=US:en"
            res = requests.get(url, timeout=10)
            if res.status_code != 200:
                continue

            root = ET.fromstring(res.content)
            for item in root.findall(".//item")[:5]:
                title = item.find("title").text or ""
                pub_date_str = item.find("pubDate").text or ""
                link = item.find("link").text or ""

                try:
                    pub_dt = parsedate_to_datetime(pub_date_str)
                except Exception:
                    continue

                if pub_dt < cutoff:
                    continue

                title_lower = title.lower()
                matched = [kw for kw in DANGER_KEYWORDS if kw in title_lower]
                dn_key = f"DN_{ticker}_{title[:20]}"
                if matched and dn_key not in sent:
                    alerts.append(
                        f"☢️ [{ticker}] 긴급 악재 감지 ({', '.join(matched)})\n"
                        f"• 헤드라인: {title}\n"
                        f"• 링크: {link}"
                    )
                    sent.append(dn_key)
                    break
        except Exception as e:
            print(f"[악재뉴스 {ticker}] 체크 오류: {e}")

    return alerts


if __name__ == "__main__":
    state = load_state()
    stock_alerts, my_tickers = check_my_stocks(state)
    watch_alerts, watch_tickers = check_watchlist(state)
    danger_alerts = check_danger_news(my_tickers + watch_tickers, state)

    if danger_alerts:
        send_telegram("🚨 [NEXUS 긴급 악재 속보 — 즉시 탈출 검토]\n\n" + "\n\n".join(danger_alerts))
    if stock_alerts:
        send_telegram("🚨 [NEXUS 보유종목 트레일링/손절 알림]\n\n" + "\n\n".join(stock_alerts))
    if watch_alerts:
        send_telegram("📡 [NEXUS 프리마켓/장중 급등 포착]\n\n" + "\n\n".join(watch_alerts))

    save_state(state)
    print(f"감시 완료 (악재:{len(danger_alerts)} / 보유:{len(stock_alerts)} / 워치:{len(watch_alerts)})")
