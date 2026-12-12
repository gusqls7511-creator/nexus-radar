import time
import threading
import subprocess
from datetime import datetime, timezone, timedelta
from realtime_watcher import run_watcher_loop

KST = timezone(timedelta(hours=9))
# 매일 자동 실행할 한국 시간 (07:30 장마감 복기+스캔 / 21:00 프리마켓 본진 스캔)
SCAN_TIMES = {"07:30", "21:00"}


def scheduler_loop():
    """매일 지정된 KST 시각에 자가학습(learner) + 전종목 풀스캔(main) 자동 실행"""
    ran_today = set()
    print(f"=== [NEXUS 스케줄러 가동] 매일 {sorted(SCAN_TIMES)} KST 자동 스캔 ===")

    while True:
        now = datetime.now(KST)
        today_str = now.strftime("%Y-%m-%d")
        hm_str = now.strftime("%H:%M")

        # 매일 자정 실행 기록 초기화
        if hm_str == "00:00":
            ran_today.clear()

        # 평일(월~토 새벽 포함) 지정 시각에 1회 실행
        key = f"{today_str}_{hm_str}"
        if hm_str in SCAN_TIMES and key not in ran_today:
            ran_today.add(key)
            print(f"\n[SCHEDULER {hm_str}] 자가학습 및 전종목 스캔 시작...")
            subprocess.run(["python", "learner.py"], check=False)
            subprocess.run(["python", "main.py", "--now"], check=False)

        time.sleep(30)


if __name__ == "__main__":
    # 1) 스케줄러를 백그라운드 스레드로 실행
    t = threading.Thread(target=scheduler_loop, daemon=True)
    t.start()

    # 2) 메인 스레드에서 24시간 실시간 감시기 가동
    run_watcher_loop()