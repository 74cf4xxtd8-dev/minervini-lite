"""장부가 멈춘 날의 텔레그램 알림: 언제 보내고, 무엇을 적고, 같은 날 두 번 보내지 않게 하는 방법
(docs/decisions/2026-12-24-ledger-missing-trades.md 4절).

보낸 뒤 GitHub 실행 기록에 표시(notice 주석)를 남긴다. 다음 실행은 공개 API로 그날 실행들의 표시를 읽고, 있으면 보내지 않는다.
API를 읽지 못하면 보낸다. 알림이 빠지는 것보다 두 번 가는 편이 낫다.
"""
from __future__ import annotations

import datetime as dt
import os

KST = dt.timezone(dt.timedelta(hours=9))
LAST_SCHEDULE = "11 14 * * 1-5"   # 마지막 재시도(23:11 KST). daily.yml 마지막 cron과 같아야 함
FINAL_BAR_TIME = dt.time(20, 5)   # 이 시각 전에는 오늘 막대가 미완성(애프터마켓 20:00 마감, 일봉은 20:00까지 누적)
WAKE_EVENT = "workflow_dispatch"  # 20:50 깨우기와 수동 실행(둘은 구별되지 않는다)
MARK = "stop-alert"


def batch_day(now: dt.datetime) -> str:
    """이 실행이 어느 날 저녁 배치인가. 20:05에 날이 바뀐다(다음 날 새벽·낮에 늦게 돈 예약은 전날 저녁 것)."""
    cut = dt.timedelta(hours=FINAL_BAR_TIME.hour, minutes=FINAL_BAR_TIME.minute)
    return (now.astimezone(KST) - cut).strftime("%Y-%m-%d")


def should_notify(schedule: str | None, last_schedule: str | None, event: str | None) -> bool:
    return event == WAKE_EVENT or schedule == last_schedule


def stop_message(why: str, last_done: str, trading_days: list[str], day: str, final: bool) -> str:
    """trading_days: 이번 실행에서 확인한 완성된 거래일. 모르면 빈 목록이고, 그때는 배치 날짜를 쓴다."""
    new = [d for d in trading_days if d > last_done]
    if len(new) > 1:
        stopped = f"{new[-1]}({new[0]}부터 {len(new)}거래일 처리 못 함)"
    elif new:
        stopped = new[0]
    elif day <= last_done:
        stopped = f"{last_done}(이미 처리한 날의 재계산)"
    else:
        stopped = f"{day}(휴장일인지 확인 못 함)"
    if not new and day <= last_done:               # 새 거래일이 생길 때까지 회차는 already_done으로 끝난다
        retry = "장부는 그대로임. 새 거래일이 생길 때까지 회차는 건너뜀(그때 전체를 다시 계산). 바로 하려면 daily를 force로 다시 실행"
    else:
        retry = ("다음 평일 저녁 회차가 다시 시도" if final else "다음 회차가 다시 시도") + "(풀리면 요약이 옴)"
    return f"장부 멈춤: {why}\n마지막 처리일 {last_done or '없음'} · 멈춘 날짜 {stopped}\n{retry}"


def mark_line(day: str) -> str:
    """이 줄을 출력하면 GitHub가 실행 기록에 주석으로 남긴다."""
    return f"::notice title={MARK}::{day}"


def _get(url: str, **params):
    import requests
    r = requests.get(url, params=params, timeout=10, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    return r.json()


def already_sent(day: str) -> bool:
    """day 저녁의 다른 실행이 이미 멈춤 알림을 보냈는가. 확인하지 못하면 False(보낸다)."""
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not repo:
        return False
    base = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{repo}"
    try:
        for run in _get(f"{base}/actions/workflows/daily.yml/runs", per_page=20)["workflow_runs"]:
            # 20:05 직전에 만들어졌거나 다음 날 다시 돌린 실행도 있으므로, 만든 때부터 마지막 갱신까지를 본다
            first, last = (batch_day(dt.datetime.fromisoformat(run[k].replace("Z", "+00:00"))) for k in ("created_at", "updated_at"))
            if run["event"] == "push" or not first <= day <= last:
                continue
            for job in _get(f"{base}/actions/runs/{run['id']}/jobs", filter="all")["jobs"]:
                if job.get("conclusion") == "skipped":
                    continue
                notes = _get(f"{base}/check-runs/{job['id']}/annotations")
                if any(a["title"] == MARK and a["message"].strip() == day for a in notes):
                    return True
    except Exception as e:  # 확인 실패가 알림을 막지 않게
        print(f"stop-alert: 이미 보냈는지 확인 못 함({type(e).__name__}), 보냄")
    return False
