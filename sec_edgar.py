import os
import time
import json
import urllib.parse
import xml.etree.ElementTree as ET
import requests
from datetime import datetime, timedelta

SEC_TICKER_CACHE = "sec_tickers_cache.json"
TOXIC_FORMS = {"S-1", "S-3", "424B5", "F-1", "F-3", "NT 10-Q", "NT 10-K", "RW"}

TOXIC_NEWS_KEYWORDS = [
    "reverse stock split",
    "reverse split",
    "public offering",
    "registered direct offering",
    "at-the-market offering",
    "delisting",
    "nasdaq deficiency",
    "chapter 11",
    "bankruptcy",
    "going concern",
]

CATALYST_NEWS_KEYWORDS = [
    "fda",
    "contract",
    "partnership",
    "acquisition",
    "merger",
    "earnings",
    "guidance",
    "upgrade",
    "buyback",
    "insider",
    "award",
    "approval",
    "phase 2",
    "phase 3",
    "revenue",
]


def _sec_headers() -> dict:
    raw_email = os.getenv("SEC_EMAIL", "").strip().strip('"').strip("'").rstrip(";")
    if not raw_email or "example.com" in raw_email:
        raw_email = "research_contact@naver.com"
    return {
        "User-Agent": f"IndividualInvestor {raw_email}",
        "Accept-Encoding": "gzip, deflate",
    }


def fetch_google_news_rss(ticker: str, max_items: int = 6) -> list[str]:
    """API 키 불필요 / 401·403 차단 없는 구글 뉴스 RSS 최신 헤드라인 수집"""
    q = urllib.parse.quote(f"{ticker} stock when:21d")
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    try:
        res = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=10)
        if res.status_code != 200:
            return []
        root = ET.fromstring(res.content)
        headlines = []
        for item in root.findall(".//item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            pub = (item.findtext("pubDate") or "")[:16].strip()
            if title:
                headlines.append(f"[{pub}] {title}" if pub else title)
        return headlines
    except Exception:
        return []


def load_cik_map() -> dict:
    """SEC 공식 티커->CIK 매핑 로드 (차단 시 구글 뉴스 RSS 독소/촉매 엔진으로 자동 전환)"""
    if os.path.exists(SEC_TICKER_CACHE):
        mtime = datetime.fromtimestamp(os.path.getmtime(SEC_TICKER_CACHE))
        if datetime.now() - mtime < timedelta(hours=24):
            with open(SEC_TICKER_CACHE, "r", encoding="utf-8") as f:
                return json.load(f)

    url = "https://www.sec.gov/files/company_tickers.json"
    try:
        res = requests.get(url, headers=_sec_headers(), timeout=12)
        res.raise_for_status()
        raw = res.json()
        cik_map = {v["ticker"].upper(): str(v["cik_str"]).zfill(10) for v in raw.values()}
        with open(SEC_TICKER_CACHE, "w", encoding="utf-8") as f:
            json.dump(cik_map, f)
        print(f"[SEC] 공식 EDGAR CIK 매핑 {len(cik_map)}개 로드 완료")
        return cik_map
    except Exception:
        print("[SEC] 공식 서버 차단 감지 -> 구글 뉴스 RSS 독소·촉매 엔진으로 자동 전환")
        return {}


def inspect_sec_and_news(ticker: str, cik_map: dict, lookback_days: int = 90) -> dict:
    """SEC EDGAR(가능 시) + 구글 뉴스 RSS 교차 검증으로 독소 차단 및 촉매 점수 산출"""
    headlines = fetch_google_news_rss(ticker, max_items=6)
    toxic_reasons = []
    catalysts = []
    bonus_score = 0
    recent_catalyst = False

    # 1) 구글 뉴스 RSS 기반 독소/촉매 1차 판독 (항상 동작)
    for h in headlines:
        hl = h.lower()
        for kw in TOXIC_NEWS_KEYWORDS:
            if kw in hl:
                toxic_reasons.append(f"뉴스독소({kw})")
                break
        for kw in CATALYST_NEWS_KEYWORDS:
            if kw in hl:
                catalysts.append(f"뉴스촉매({kw})")
                bonus_score += 5
                recent_catalyst = True
                break

    # 2) SEC EDGAR 정밀 공시 조회 (CIK 매핑 성공 시 추가 실행)
    cik = cik_map.get(ticker.upper())
    if cik:
        time.sleep(0.15)
        url = f"https://data.sec.gov/submissions/CIK{cik}.json"
        try:
            res = requests.get(url, headers=_sec_headers(), timeout=12)
            if res.status_code == 200:
                recent = res.json().get("filings", {}).get("recent", {})
                forms = recent.get("form", [])
                dates = recent.get("filingDate", [])
                items_list = recent.get("items", [])

                cutoff_90 = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
                cutoff_30 = (datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d")
                cutoff_14 = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")

                for form, fdate, items in zip(forms, dates, items_list):
                    if fdate < cutoff_90:
                        break
                    form_u = form.upper()
                    item_str = ",".join(items) if isinstance(items, list) else str(items or "")

                    if form_u in TOXIC_FORMS or form_u.startswith("424B"):
                        toxic_reasons.append(f"{form_u}({fdate})")
                    elif form_u in {"8-K", "6-K"}:
                        if "3.01" in item_str:
                            toxic_reasons.append(f"상폐경고 8-K 3.01({fdate})")
                        if "3.02" in item_str:
                            toxic_reasons.append(f"미등록 신주발행 8-K 3.02({fdate})")
                        if fdate >= cutoff_14:
                            recent_catalyst = True
                        if fdate >= cutoff_30:
                            if "1.01" in item_str:
                                catalysts.append(f"중요계약 8-K 1.01({fdate})")
                                bonus_score += 12
                            if "2.02" in item_str:
                                catalysts.append(f"실적발표 8-K 2.02({fdate})")
                                bonus_score += 8
                    if fdate >= cutoff_30 and form_u in {"4", "SC 13D", "SC 13D/A", "SC 13G"}:
                        catalysts.append(f"지분공시 {form_u}({fdate})")
                        bonus_score += 8
                        recent_catalyst = True
        except Exception:
            pass

    return {
        "toxic": len(toxic_reasons) > 0,
        "reasons": list(dict.fromkeys(toxic_reasons))[:5],
        "catalysts": list(dict.fromkeys(catalysts))[:5],
        "bonus_score": min(bonus_score, 30),
        "recent_catalyst": recent_catalyst,
        "headlines": headlines,
    }