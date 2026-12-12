import os
import json
import time
import requests
import yfinance as yf
from bs4 import BeautifulSoup
from datetime import datetime, timedelta

INSIDER_CACHE = "insider_cache.json"


def fetch_openinsider_cluster_buys(min_insiders: int = 2, days: int = 14) -> dict:
    """
    OpenInsider에서 최근 임원 장내 매수(Code P) 및 집단 매수(Cluster Buy) 종목 수집.
    반환: { "TICKER": {"insiders": 3, "total_usd": 450000, "latest_date": "2026-12-10"} }
    """
    if os.path.exists(INSIDER_CACHE):
        mtime = datetime.fromtimestamp(os.path.getmtime(INSIDER_CACHE))
        if datetime.now() - mtime < timedelta(hours=6):
            with open(INSIDER_CACHE, "r", encoding="utf-8") as f:
                return json.load(f)

    url = (
        f"http://openinsider.com/screener?s=&o=&pl=0.3&ph=30&ll=&lh=&fd={days}"
        f"&fdr=&td=0&tdr=&fdlyl=&fdlyh=&daysago=&xp=1&vl=25&vh=&ocl=&och="
        f"&sic1=-1&sicl=100&sich=9999&grp=2&nfl=&nfh=&nil={min_insiders}&nih="
        f"&nol=&noh=&v2l=&v2h=&oc2l=&oc2h=&sortcol=0&cnt=100&page=1"
    )
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    result = {}

    try:
        res = requests.get(url, headers=headers, timeout=15)
        res.raise_for_status()
        soup = BeautifulSoup(res.text, "html.parser")
        table = soup.find("table", class_="tinytable")
        if not table:
            return {}

        rows = table.find_all("tr")[1:]
        for row in rows:
            cols = [c.get_text(strip=True) for c in row.find_all("td")]
            if len(cols) < 12:
                continue
            ticker = cols[3].upper().strip()
            if not ticker.isalpha():
                continue
            latest_date = cols[2][:10]
            try:
                insiders_cnt = int(cols[6])
            except ValueError:
                insiders_cnt = min_insiders
            total_usd = 0
            for c in reversed(cols):
                if "$" in c:
                    val_str = c.replace("$", "").replace(",", "").replace("+", "").strip()
                    try:
                        total_usd = int(float(val_str))
                        break
                    except ValueError:
                        continue

            result[ticker] = {
                "insiders": insiders_cnt,
                "total_usd": total_usd,
                "latest_date": latest_date,
            }

        with open(INSIDER_CACHE, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        print(f"[INSIDER] OpenInsider 집단 매수 {len(result)}개 종목 수집 완료")
    except Exception as e:
        print(f"[WARN] OpenInsider 수집 실패 (스캔은 계속 진행): {e}")

    return result


def calc_cash_runway(ticker: str) -> dict:
    """
    분기 대차대조표/현금흐름표로 '현금 생존기간(Cash Runway, 개월)' 계산.
    - 흑자 기업(영업현금흐름 >= 0): runway_months = 999 (오퍼링 위험 낮음)
    - 적자 기업: (현금및단기투자 / 분기현금소진액) * 3개월
    - 9개월 미만이면 'offering_risk = True' (장중 기습 유상증자 고위험)
    """
    try:
        t = yf.Ticker(ticker)
        bs = t.quarterly_balance_sheet
        cf = t.quarterly_cashflow

        cash = 0.0
        if bs is not None and not bs.empty:
            for key in ["Cash Cash Equivalents And Short Term Investments", "Cash And Cash Equivalents"]:
                if key in bs.index:
                    val = bs.loc[key].dropna()
                    if not val.empty:
                        cash = float(val.iloc[0])
                        break

        ocf = 0.0
        if cf is not None and not cf.empty:
            for key in ["Operating Cash Flow", "Free Cash Flow"]:
                if key in cf.index:
                    val = cf.loc[key].dropna()
                    if not val.empty:
                        ocf = float(val.iloc[0])
                        break

        if cash <= 0 and ocf == 0:
            return {"cash_m": None, "runway_months": None, "offering_risk": False, "status": "데이터없음"}

        if ocf >= 0:
            return {
                "cash_m": round(cash / 1_000_000, 2),
                "runway_months": 999,
                "offering_risk": False,
                "status": "흑자(안전)",
            }

        quarterly_burn = abs(ocf)
        runway_months = round((cash / quarterly_burn) * 3.0, 1) if quarterly_burn > 0 else 999
        offering_risk = runway_months < 9.0

        return {
            "cash_m": round(cash / 1_000_000, 2),
            "runway_months": runway_months,
            "offering_risk": offering_risk,
            "status": f"고위험({runway_months}개월)" if offering_risk else f"양호({runway_months}개월)",
        }
    except Exception:
        return {"cash_m": None, "runway_months": None, "offering_risk": False, "status": "조회실패"}


if __name__ == "__main__":
    print("=== [1단계 테스트] OpenInsider 집단 매수 & Cash Runway ===")
    buys = fetch_openinsider_cluster_buys(min_insiders=2, days=14)
    for sym, info in list(buys.items())[:5]:
        rw = calc_cash_runway(sym)
        print(f"  • {sym}: 임원 {info['insiders']}명 매수 (${info['total_usd']:,}) | 현금생존: {rw['status']} (보유현금 ${rw['cash_m']}M)")