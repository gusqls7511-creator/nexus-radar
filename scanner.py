import io
import logging
import requests
import numpy as np
import pandas as pd
import yfinance as yf
from sec_edgar import load_cik_map, inspect_sec_and_news
from insider_cash import fetch_openinsider_cluster_buys, calc_cash_runway

logging.getLogger("yfinance").setLevel(logging.CRITICAL)

HIGH_RISK_COUNTRIES = {"China", "Hong Kong", "Cayman Islands"}


def fetch_us_universe() -> list[str]:
    """NASDAQ Trader 공식 심볼 목록에서 ETF, 워런트, 우선주 제외 일반 보통주 추출"""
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
    """단일 종목 6개월 일봉으로 VCP, OBV 매집, Up/Down 거래량 비율, 거래량 폭발 계산"""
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


def run_full_scan(max_universe: int | None = None) -> list[dict]:
    """Stage 1(일봉 고속 스캔) + Stage 2(내부자·현금생존·독소·뉴스 통합 필터)"""
    insider_map = fetch_openinsider_cluster_buys(min_insiders=2, days=14)
    tickers = fetch_us_universe()
    if max_universe:
        tickers = sorted(set(tickers[:max_universe]) | set(insider_map.keys()))

    chunk_size = 150
    total_chunks = (len(tickers) + chunk_size - 1) // chunk_size
    print(f"[STAGE 1] 총 {len(tickers)}개 미국 보통주 고속 스캔 시작 ({total_chunks}청크)...")

    r1_list, r2_list, r3_list = [], [], []

    for idx_c, i in enumerate(range(0, len(tickers), chunk_size), 1):
        chunk = tickers[i:i + chunk_size]
        if idx_c == 1 or idx_c % 5 == 0 or idx_c == total_chunks:
            print(f"  -> 진행률 [{idx_c}/{total_chunks}] (R1:{len(r1_list)} / R2:{len(r2_list)} / R3:{len(r3_list)})")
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

                # [레이더 1: 안전 스윙 선취매] VCP 압축 + 정배열 + 은밀한 매집 (또는 내부자 집단매수 + 정배열)
                is_radar1 = (
                    3.0 <= m["price"] <= 150.0
                    and m["dollar_vol_20"] >= 3_000_000
                    and -2.5 <= m["daily_chg_pct"] <= 8.0
                    and m["is_stage2"]
                    and (
                        (m["vcp_contraction"] <= 0.80 and m["bbw_percentile"] <= 40.0 and m["up_down_vol_ratio"] >= 1.20)
                        or (is_insider and m["obv_pos"] >= 0.65)
                    )
                )

                # [레이더 2: 초저유통 이벤트 저격]
                is_radar2 = (
                    not is_radar1
                    and 0.8 <= m["price"] <= 6.0
                    and m["dollar_vol_20"] >= 300_000
                    and 2.0 <= m["daily_chg_pct"] <= 25.0
                    and m["max_vol_ratio_3d"] >= 5.0
                    and m["close_pos_in_bar"] >= 0.60
                    and m["obv_pos"] >= 0.85
                )

                # [레이더 3: 초저가 광기 펌핑 Day-1 저격]
                is_radar3 = (
                    not is_radar1 and not is_radar2
                    and 0.15 <= m["price"] <= 2.50
                    and m["vol_ratio_today"] >= 10.0
                    and 10.0 <= m["daily_chg_pct"] <= 80.0
                    and m["close_pos_in_bar"] >= 0.50
                )

                if is_radar1:
                    m["ticker"], m["radar_type"] = sym, "RADAR1_SWING"
                    q_score = 50 + int((1 - m["vcp_contraction"]) * 30) + int(min(m["up_down_vol_ratio"], 2.5) * 8)
                    m["quant_score"] = min(q_score + (15 if is_insider else 0), 95)
                    r1_list.append(m)
                elif is_radar2:
                    m["ticker"], m["radar_type"] = sym, "RADAR2_EVENT"
                    q_score = 50 + int(min(m["max_vol_ratio_3d"], 8.0) * 5)
                    m["quant_score"] = min(q_score + (15 if is_insider else 0), 95)
                    r2_list.append(m)
                elif is_radar3:
                    m["ticker"], m["radar_type"] = sym, "RADAR3_PUMP"
                    m["quant_score"] = min(60 + int(min(m["vol_ratio_today"], 30.0)), 95)
                    r3_list.append(m)
            except Exception:
                continue

    r1_list.sort(key=lambda x: x["quant_score"], reverse=True)
    r2_list.sort(key=lambda x: x["quant_score"], reverse=True)
    r3_list.sort(key=lambda x: x["quant_score"], reverse=True)
    pre_candidates = r1_list[:20] + r2_list[:10] + r3_list[:10]
    print(f"[STAGE 2] 1차 통과 {len(pre_candidates)}개 -> 역분할/현금생존/내부자/독소 필터링 중...")

    cik_map = load_cik_map()
    verified_r1, verified_r2 = [], []
    one_year_ago = pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=365)

    for cand in pre_candidates:
        sym = cand["ticker"]
        rt = cand["radar_type"]
        ins_info = insider_map.get(sym)
        ins_bonus = 20 if ins_info else 0

        try:
            t_obj = yf.Ticker(sym)
            rw = calc_cash_runway(sym)

            # [레이더 3] 초저가 펌핑주는 국가/역분할 우회하되 현금생존 경고만 부착
            if rt == "RADAR3_PUMP":
                cand.update({
                    "market_cap": 0, "float_shares": 0, "country": "PUMP_WATCH",
                    "sector": "High-Risk Microcap", "sec_catalysts": ["Day-1 거래량 10배+ 폭발"],
                    "sec_bonus": 15 + ins_bonus, "headlines": [],
                    "insider_info": ins_info, "cash_runway_status": rw["status"],
                    "total_pre_score": cand["quant_score"] + 15 + ins_bonus,
                })
                verified_r2.append(cand)
                continue

            # 1) 역분할(주식병합) 킬러
            splits = t_obj.splits
            if splits is not None and not splits.empty:
                splits.index = pd.to_datetime(splits.index, utc=True)
                if (splits[splits.index >= one_year_ago] < 1.0).any():
                    print(f"  [X 역분할 차단] {sym}")
                    continue

            # 2) 현금 생존기간(Cash Runway) 오퍼링 사전 차단 (9개월 미만 탈락)
            if rw["offering_risk"]:
                print(f"  [X 오퍼링 고위험 차단] {sym} (현금생존: {rw['status']})")
                continue

            # 3) 시총·유통주식수 (fast_info 사용 -> 401 없음)
            mcap, float_shares = 0, 0
            try:
                fi = t_obj.fast_info
                mcap = int(fi.get("marketCap") or fi.get("market_cap") or 0)
                float_shares = int(fi.get("shares") or 0)
            except Exception:
                pass

            if rt == "RADAR2_EVENT" and ((mcap > 60_000_000) or (float_shares > 10_000_000)):
                continue

            # 4) SEC + 구글 뉴스 RSS 독소/촉매 검사
            sec = inspect_sec_and_news(sym, cik_map, lookback_days=90)
            if sec["toxic"]:
                print(f"  [X 독소 차단] {sym}: {', '.join(sec['reasons'])}")
                continue

            if rt == "RADAR2_EVENT" and not (sec["recent_catalyst"] or sec["headlines"] or ins_info):
                print(f"  [X 무재료 스파이크 차단] {sym}")
                continue

            cand.update({
                "market_cap": mcap,
                "float_shares": float_shares,
                "country": "US",
                "sector": "Verified",
                "sec_catalysts": sec["catalysts"],
                "sec_bonus": sec["bonus_score"] + ins_bonus,
                "headlines": sec["headlines"],
                "insider_info": ins_info,
                "cash_runway_status": rw["status"],
                "total_pre_score": cand["quant_score"] + sec["bonus_score"] + ins_bonus,
            })

            if rt == "RADAR1_SWING":
                verified_r1.append(cand)
            else:
                verified_r2.append(cand)
        except Exception as e:
            print(f"  [WARN] {sym} 건너뜀: {e}")
            continue

    verified_r1.sort(key=lambda x: x["total_pre_score"], reverse=True)
    verified_r2.sort(key=lambda x: x["total_pre_score"], reverse=True)
    return verified_r1[:7] + verified_r2[:5]