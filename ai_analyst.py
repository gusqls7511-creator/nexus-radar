import os
import json
import requests
from google import genai
from google.genai import types


def _clean_env(key: str) -> str:
    return os.getenv(key, "").strip().strip('"').strip("'").rstrip(";")


def analyze_with_ai(candidates: list[dict]) -> list[dict]:
    if not candidates:
        return []

    client = genai.Client(api_key=_clean_env("GEMINI_API_KEY"))

    learning_note = ""
    if os.path.exists("learning_context.txt"):
        with open("learning_context.txt", "r", encoding="utf-8") as f:
            learning_note = f.read().strip()

    prompt = f"""
당신은 월스트리트 멀티 에이전트 투자위원회(TradingAgents 구조)입니다.
아래 미국 주식 후보군에 대해 각 종목마다 반드시 3단계 내부 토론을 거친 뒤 최종 선취매 종목(최대 5개)을 JSON으로 출력하세요.

[3단계 내부 토론 규칙]
1. 매수파(Bull Analyst): 거래량 폭발, VCP 압축, 내부자 집단 매수(insider_buys), SEC/뉴스 촉매로 단기 +50~100%+ 상승 여력을 주장.
2. 의심파(Bear/Short Analyst): 현금 생존기간(cash_runway), 유상증자(오퍼링) 가능성, 윗꼬리 설거지, 악성 매물대 등 치명적 함정을 냉혹하게 반박.
3. 리스크 매니저(Final Judge): 양측 논리를 종합해 100점 만점으로 최종 점수를 매기고, 75점 미만(훼이크/오퍼링 고위험)은 과감히 탈락시킴.

[후보 데이터]
{json.dumps(candidates, ensure_ascii=False, indent=2)}

[필수 출력 JSON 스키마]
{{
  "picks": [
    {{
      "ticker": "심볼",
      "radar_type": "RADAR1_SWING / RADAR2_EVENT / RADAR3_PUMP",
      "ai_score": 0~100 정수,
      "grade": "S(85+) / A(75~84)",
      "bull_thesis": "매수파 핵심 근거 1~2줄",
      "bear_warning": "의심파 핵심 반박(오퍼링/매물대 등) 1줄",
      "buy_band_low": 숫자(달러),
      "buy_band_high": 숫자(달러),
      "breakout_trigger": 숫자(달러),
      "stop_loss": 숫자(달러),
      "target_1": 숫자(달러),
      "target_2": 숫자(달러)
    }}
  ]
}}
"""
    res = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )

    raw_text = (res.text or "").strip()
    if raw_text.startswith("```"):
        raw_text = raw_text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

    parsed = json.loads(raw_text)
    picks = parsed if isinstance(parsed, list) else parsed.get("picks", [])
    picks = [p for p in picks if p.get("ai_score", 0) >= 75]
    picks.sort(key=lambda x: x["ai_score"], reverse=True)
    return picks[:5]


def send_telegram(text: str):
    token = _clean_env("TELEGRAM_BOT_TOKEN")
    chat_id = _clean_env("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("[TELEGRAM 미설정] 콘솔 출력:\n", text)
        return
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    try:
        r = requests.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=10)
        if r.status_code != 200:
            print(f"[WARN] 텔레그램 전송 실패({r.status_code}): {r.text}")
    except Exception as e:
        print(f"[WARN] 텔레그램 연결 오류: {e}")


def format_and_broadcast(picks: list[dict], raw_map: dict, label: str):
    if not picks:
        send_telegram(
            f"📡 <b>[NEXUS RADAR v5.0 - {label}]</b>\n"
            f"찬반 토론(75점+)을 통과한 선취매 종목이 없습니다. 현금 관망 권장."
        )
        return

    send_telegram(
        f"🎯 <b>[NEXUS RADAR v5.0 | {label}]</b>\n"
        f"내부자 매수·현금생존·AI 찬반토론 통과 — 상위 {len(picks)}종목\n"
    )

    for idx, p in enumerate(picks, 1):
        sym = p["ticker"]
        raw = raw_map.get(sym, {})
        rt = p.get("radar_type", "")
        tag = (
            "🛡️ 스윙 선취매" if rt == "RADAR1_SWING"
            else ("🔥 초저가 펌핑 저격" if rt == "RADAR3_PUMP" else "⚡ 초저유통 이벤트")
        )
        mcap_val = raw.get("market_cap") or 0
        mcap_str = f"${round(mcap_val / 1_000_000, 1)}M" if mcap_val > 0 else "N/A"
        rw_status = raw.get("cash_runway_status", "미확인")
        ins = raw.get("insider_info")
        ins_str = f"임원 {ins['insiders']}명 매수(${ins['total_usd']:,})" if ins else "없음"

        msg = (
            f"<b>#{idx} {sym} — {p['ai_score']}점 ({p['grade']}등급)</b>\n"
            f"• 트랙: {tag}\n"
            f"• 현재가: ${raw.get('price')} ({raw.get('daily_chg_pct')}%) | 시총 {mcap_str}\n"
            f"• 현금생존(오퍼링방어): <b>{rw_status}</b> | 내부자: <b>{ins_str}</b>\n\n"
            f"🟢 <b>매수파(Bull):</b> {p.get('bull_thesis')}\n"
            f"🔴 <b>의심파(Bear):</b> {p.get('bear_warning')}\n\n"
            f"💰 <b>토스증권 지정가 시나리오</b>\n"
            f"• 매수 밴드: <b>${p['buy_band_low']} ~ ${p['buy_band_high']}</b> (돌파 ${p['breakout_trigger']})\n"
            f"• 손절선(자동감시): <b>${p['stop_loss']}</b>\n"
            f"• 익절 목표: 1차 ${p['target_1']} / 2차 ${p['target_2']}"
        )
        send_telegram(msg)
