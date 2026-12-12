import io
import logging
import requests
import numpy as np
import pandas as pd
import yfinance as yf
from sec_edgar import load_cik_map, inspect_sec_and_news
from insider_cash import fetch_openinsider_cluster_buys, calc_cash_runway

logging.getLogger("yfinance").setLevel(logging.CRITICAL)

HARD_CATALYST_KEYWORDS = [
    "fda", "approval", "approved", "clearance", "phase 2", "phase 3", "clinical",
    "breakthrough", "contract", "award", "partnership", "collaboration", "exclusive",
    "merger", "acquisition", "acquire", "buyout", "tender offer", "patent",
    "government", "defense", "pentagon", "dod", "ai ", "artificial intelligence",
    "milestone", "positive results", "data readout", "fast track"
]


def fetch_us_universe() -> list[str]:
    tickers = set()
    urls = [
        ("https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt", "Symbol", "ETF"),
        ("https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt", "ACT Symbol", "ETF"),
    ]
    for url, sym_col, etf_col in urls:
        try:
            res = requests.get(url, timeout=15)
            df = pd.read_csv(io.StringIO(res.text), sep="|")
            df = df[df[etf_col] == "N"]
            for sym in df[sym_col].dropna().astype(str):
                if sym.isalpha() and len(sym) <= 4:
                    tickers.add(sym)
        except Exception as e:
            print(f"[WARN] 심볼 로드 실패({url}): {e}")
    return sorted(tickers)


def calc_quant_metrics(df: pd.DataFrame) -> dict | None:
    if df is None or len(df) < 65:
        return None
    df = df.dropna(subset=["Open", "High", "Low", "Close", "Volume"])
    if len(df) < 65:
        return None

    close = df["Close"].squeeze()
    high = df["High"].squeeze()
    low = df["Low"].squeeze()
    vol = df["Volume"].squeeze()

    curr_close = float(close.iloc[-1])
    prev_close = float(close.iloc[-2])
    if prev_close <= 0 or curr_close <= 0:
        return None
    daily_chg_pct = ((curr_close - prev_close) / prev_close) * 100

    avg_vol_20 = float(vol.iloc[-21:-1].mean())
    curr_vol = float(vol.iloc[-1])
    dollar_vol_20 = float((close * vol).iloc[-20:].mean())
    vol_ratio_today = curr_vol / avg_vol_20 if avg_vol_20 > 0 else 0

    sma20 = float(close.rolling(20).mean().iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    is_stage2 = (curr_close > sma20) and (sma20 >= sma50 * 0.98)

    daily_range_pct = (high - low) / close
    range_10d = float(daily_range_pct.iloc[-10:].mean())
    range_prev_30d = float(daily_range_pct.iloc[-40:-10].mean())
    vcp_contraction = (range_10d / range_prev_30d) if range_prev_30d > 0 else 1.0

    ma20_s = close.rolling(20).mean()
    std20_s = close.rolling(20).std()
    bb_width = (4 * std20_s) / ma20_s
    curr_bbw = float(bb_width.iloc[-1])
    bbw_percentile = float((bb_width.iloc[-60:] <= curr_bbw).mean() * 100)

    ret = close.pct_change().iloc[-20:]
    v20 = vol.iloc[-20:]
    up_vol = float(v20[ret > 0].mean()) if (ret > 0).any() else 0
    dn_vol = float(v20[ret < 0].mean()) if (ret < 0).any() else 1
    up_down_vol_ratio = up_vol / dn_vol if dn_vol > 0 else 1.0

    obv = (np.sign(close.diff().fillna(0)) * vol).cumsum()
    obv_60_high = float(obv.iloc[-60:].max())
    obv_60_low = float(obv.iloc[-60:].min())
    obv_pos = (float(obv.iloc[-1]) - obv_60_low) / (obv_60_high - obv_60_low + 1e-9)

    high_20d = float(high.iloc[-20:].max())
    dist_to_breakout_pct = ((curr_close - high_20d) / high_20d) * 100

    today_range = float(high.iloc[-1] - low.iloc[-1])
    close_pos_in_bar = (curr_close - float(low.iloc[-1])) / today_range if today_range > 0 else 0.5
    max_vol_ratio_3d = float((vol.iloc[-3:] / (avg_vol_20 + 1e-9)).max())

    return {
        "price": round(curr_close, 2),
        "daily_chg_pct": round(daily_chg_pct, 2),
        "dollar_vol_20": round(dollar_vol_20, 0),
        "vol_ratio_today": round(vol_ratio_today, 2),
        "max_vol_ratio_3d": round(max_vol_ratio_3d, 2),
        "is_stage2": is_stage2,
        "vcp_contraction": round(vcp_contraction, 3),
        "bbw_percentile": round(bbw_percentile, 1),
        "up_down_vol_ratio": round(up_down_vol_ratio, 2),
        "obv_pos": round(obv_pos, 3),
        "high_20d": round(high_20d, 2),
        "sma20": round(sma20, 2),
        "dist_to_breakout_pct": round(dist_to_breakout_pct, 2),
        "close_pos_in_bar": round(close_pos_in_bar, 2),
    }


def has_hard_catalyst(headlines: list[str], sec_catalysts: list[str]) -> list[str]:
    found = []
    combined = " ".join(headlines + sec_catalysts).lower()
    for kw in HARD_CATALYST_KEYWORDS:
        if kw in combined:
            found.append(kw.strip().upper())
    return list(dict.fromkeys(found))


def run_full_scan(max_universe: int | None = None) -> list[dict]:
    """100%~1,000% 사냥 모드: 극저유통(Low Float) + 대형 재료(Hard Catalyst) 최우선"""
    insider_map = fetch_openinsider_cluster_buys(min_insiders=2, days=14)
    tickers = fetch_us_universe()
    if max_universe:
        tickers = sorted(set(tickers[:max_universe]) | set(insider_map.keys()))

    chunk_size = 150
    total_chunks = (len(tickers) + chunk_size - 1) // chunk_size
    print(f"[STAGE 1 - 100%+ 사냥 모드] 총 {len(tickers)}개 스캔 시작 ({total_chunks}청크)...")

    r3_list, r2_list, r1_list = [], [], []

    for idx_c, i in enumerate(range(0, len(tickers), chunk_size), 1):
        chunk = tickers[i:i + chunk_size]
        if idx_c == 1 or idx_c % 5 == 0 or idx_c == total_chunks:
            print(f"  -> 진행률 [{idx_c}/{total_chunks}] (폭발:{len(r3_list)} / 초입:{len(r2_list)} / 압축:{len(r1_list)})")
        try:
            data = yf.download(
                chunk, period="6mo", interval="1d", group_by="ticker",
                threads=True, progress=False, auto_adjust=False,
            )
        except Exception:
            continue

        is_multi = isinstance(data.columns, pd.MultiIndex)
        for sym in chunk:
            try:
                df = data[sym] if (is_multi and sym in data.columns.get_level_values(0)) else (None if is_multi else data)
                m = calc_quant_metrics(df)
                if not m:
                    continue

                is_insider = sym in insider_map

                # [트랙 3: Day-1 폭발 러너] 거래량 8배+ & 급등
                is_radar3 = (
                    0.30 <= m["price"] <= 12.0
                    and m["vol_ratio_today"] >= 8.0
                    and 10.0 <= m["daily_chg_pct"] <= 150.0
                    and m["close_pos_in_bar"] >= 0.50
                )

                # [트랙 2: 초입 수급 폭발 (아직 안 튄 자리)] 거래량 4배+ & 상승률 3~30%
                is_radar2 = (
                    not is_radar3
                    and 0.50 <= m["price"] <= 15.0
                    and m["dollar_vol_20"] >= 200_000
                    and 3.0 <= m["daily_chg_pct"] <= 30.0
                    and m["max_vol_ratio_3d"] >= 4.0
                    and m["close_pos_in_bar"] >= 0.55
                    and m["obv_pos"] >= 0.70
                )

                # [트랙 1: 소형주 돌파 직전 압축]
                is_radar1 = (
                    not is_radar3 and not is_radar2
                    and 1.0 <= m["price"] <= 20.0
                    and m["dollar_vol_20"] >= 500_000
                    and -1.0 <= m["daily_chg_pct"] <= 10.0
                    and m["is_stage2"]
                    and (
                        (m["vcp_contraction"] <= 0.75 and m["bbw_percentile"] <= 40.0 and m["up_down_vol_ratio"] >= 1.30)
                        or (is_insider and m["obv_pos"] >= 0.65)
                    )
                )

                if is_radar3:
                    m["ticker"], m["radar_type"] = sym, "RADAR3_RUNNER"
                    m["quant_score"] = min(65 + int(min(m["vol_ratio_today"], 30.0)), 98)
                    r3_list.append(m)
                elif is_radar2:
                    m["ticker"], m["radar_type"] = sym, "RADAR2_IGNITION"
                    q_score = 58 + int(min(m["max_vol_ratio_3d"], 10.0) * 4)
                    m["quant_score"] = min(q_score + (15 if is_insider else 0), 96)
                    r2_list.append(m)
                elif is_radar1:
                    m["ticker"], m["radar_type"] = sym, "RADAR1_COIL"
                    q_score = 50 + int((1 - m["vcp_contraction"]) * 30) + int(min(m["up_down_vol_ratio"], 2.5) * 8)
                    m["quant_score"] = min(q_score + (15 if is_insider else 0), 92)
                    r1_list.append(m)
            except Exception:
                continue

    r3_list.sort(key=lambda x: x["quant_score"], reverse=True)
    r2_list.sort(key=lambda x: x["quant_score"], reverse=True)
    r1_list.sort(key=lambda x: x["quant_score"], reverse=True)

    pre_candidates = r3_list[:15] + r2_list[:15] + r1_list[:10]
    print(f"[STAGE 2] 1차 통과 {len(pre_candidates)}개 -> 극저유통/대형재료/독소 정밀 필터링 중...")

    cik_map = load_cik_map()
    verified_runners, verified_coils = [], []
    one_year_ago = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=365)

    for cand in pre_candidates:
        sym = cand["ticker"]
        rt = cand["radar_type"]
        ins_info = insider_map.get(sym)
        ins_bonus = 20 if ins_info else 0

        try:
            t_obj = yf.Ticker(sym)
            rw = calc_cash_runway(sym)

            # 1) 시총 & 실제 유통주식수(Float) 체크
            mcap, float_shares = 0, 0
            try:
                fi = t_obj.fast_info
                mcap = int(fi.get("marketCap") or fi.get("market_cap") or 0)
                float_shares = int(fi.get("shares") or 0)
            except Exception:
                pass

            # 대형주 원천 차단 (시총 3억 달러 초과 탈락)
            if mcap > 300_000_000:
                continue

            # 극저유통 가산점 (1,000만 주 이하 우선, 5,000만 주 초과 묵직한 종목 차단)
            if rt in ("RADAR3_RUNNER", "RADAR2_IGNITION") and float_shares > 50_000_000:
                continue
            float_bonus = 15 if (0 < float_shares <= 10_000_000) else 0

            # 2) 최근 1년 역분할 차단
            splits = t_obj.splits
            if splits is not None and not splits.empty:
                splits.index = pd.to_datetime(splits.index, utc=True)
                if (splits[splits.index >= one_year_ago] < 1.0).any():
                    print(f"  [X 역분할 차단] {sym}")
                    continue

            # 3) SEC + 뉴스 독소/대형 재료 검사 (무재료 펌핑 차단!)
            sec = inspect_sec_and_news(sym, cik_map, lookback_days=60)
            if sec["toxic"]:
                print(f"  [X 독소/오퍼링 차단] {sym}: {', '.join(sec['reasons'])}")
                continue

            hard_cats = has_hard_catalyst(sec["headlines"], sec["catalysts"])
            # 급등 트랙(R3, R2)은 진짜 재료(FDA/계약/M&A 등)나 내부자 매수가 없으면 탈락
            if rt in ("RADAR3_RUNNER", "RADAR2_IGNITION") and not (hard_cats or ins_info):
                print(f"  [X 무재료 펌핑 차단] {sym}")
                continue

            cat_bonus = 25 if hard_cats else 0
            cand.update({
                "market_cap": mcap,
                "float_shares": float_shares,
                "country": "US_LOW_FLOAT",
                "sector": f"LowFloat({float_shares // 1_000_000}M)" if float_shares else "MicroCap",
                "sec_catalysts": hard_cats + sec["catalysts"],
                "sec_bonus": sec["bonus_score"] + ins_bonus + float_bonus + cat_bonus,
                "headlines": sec["headlines"],
                "insider_info": ins_info,
                "cash_runway_status": rw["status"],
                "total_pre_score": cand["quant_score"] + sec["bonus_score"] + ins_bonus + float_bonus + cat_bonus,
            })

            if rt in ("RADAR3_RUNNER", "RADAR2_IGNITION"):
                verified_runners.append(cand)
            else:
                verified_coils.append(cand)
        except Exception as e:
            print(f"  [WARN] {sym} 건너뜀: {e}")
            continue

    verified_runners.sort(key=lambda x: x["total_pre_score"], reverse=True)
    verified_coils.sort(key=lambda x: x["total_pre_score"], reverse=True)
    return verified_runners[:9] + verified_coils[:3]
