import sys
from datetime import datetime
from dotenv import load_dotenv
from apscheduler.schedulers.blocking import BlockingScheduler
from db import init_db, save_signal, update_performance
from scanner import run_full_scan
from ai_analyst import analyze_with_ai, format_and_broadcast

load_dotenv()

def run_pipeline(label: str = "수동 스캔", test_limit: int | None = None):
    print(f"\n========== [{datetime.now().strftime('%Y-%m-%d %H:%M')}] {label} 시작 ==========")
    init_db()

    # 1. 기존 추천 종목 MFE/MAE 성적 자동 채점
    update_performance()

    # 2. 전 종목 2-트랙 스캔 + 독소/역분할 차단
    verified = run_full_scan(max_universe=test_limit)
    print(f"[STAGE 3] 독소 필터 통과 최종 후보: {[c['ticker'] for c in verified]}")

    # 3. AI 스코어링 & 텔레그램 브리핑
    picks = analyze_with_ai(verified)
    raw_map = {c["ticker"]: c for c in verified}
    format_and_broadcast(picks, raw_map, label)

    # 4. DB 기록 (향후 10거래일 사후 검증용)
    today = datetime.now().strftime("%Y-%m-%d")
    for p in picks:
        sym = p["ticker"]
        raw = raw_map.get(sym, {})
        save_signal({
            "scan_date": today,
            "ticker": sym,
            "radar_type": p["radar_type"],
            "entry_price": raw.get("price", p["buy_band_high"]),
            "stop_price": p["stop_loss"],
            "target_price": p["target_1"],
            "ai_score": p["ai_score"],
            "grade": p["grade"],
            "sec_tags": ", ".join(raw.get("sec_catalysts", [])),
            "rationale": " | ".join(p.get("reasons_3lines", [])),
        })
    print(f"========== {label} 완료 (선정: {len(picks)}종목) ==========\n")

if __name__ == "__main__":
    if "--test" in sys.argv:
        # 빠른 동작 확인용 (앞 300종목만 30초 테스트)
        run_pipeline("빠른 테스트(300종목)", test_limit=300)
    elif "--now" in sys.argv:
        # 미국 전 종목 즉시 풀 스캔 (~3분 소요)
        run_pipeline("즉시 전종목 풀스캔")
    else:
        # 매일 06:30(장마감 후) / 21:30(프리마켓 점검) 자동 실행
        scheduler = BlockingScheduler(timezone="Asia/Seoul")
        scheduler.add_job(run_pipeline, "cron", day_of_week="tue-sat", hour=6, minute=30, args=["장마감 정규 스캔"])
        scheduler.add_job(run_pipeline, "cron", day_of_week="mon-fri", hour=21, minute=30, args=["프리마켓 최종 점검"])
        print("🚀 NEXUS RADAR v2.0 스케줄러 대기 중 (화~토 06:30 / 월~금 21:30 KST)...")
        scheduler.start()