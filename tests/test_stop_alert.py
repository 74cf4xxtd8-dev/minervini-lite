"""멈춤 알림(minervini/alerts.py)과 상장목록 감소 판정 시험.

daily.main()을 처음부터 끝까지 돌린다. 텔레그램과 GitHub API는 가짜다(실제 발송·접속 없음).
"""
import datetime as dt
import json
import re
import shutil

import pandas as pd
import pytest

from minervini import alerts, daily
from minervini.collect import PRICE_COLS, FetchResult
from test_ledger_missing import DATES, DAY0, DAY1, FRAMES, run_day, trades

WAKE, CRON1, LAST = ("workflow_dispatch", ""), ("schedule", "41 11 * * 1-5"), ("schedule", daily.LAST_SCHEDULE)
DAY2 = str(DATES[-6].date())
REAL_RUN = daily.run


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    led = tmp_path_factory.mktemp("base") / "ledger"
    assert run_day(led, DAY0)["status"] == "processed"
    t = trades(led)
    return led, sorted(t[t.status == "open"].code)[0]


class World:
    """배치 실행 환경: 장부, 보낸 메시지, GitHub 실행 기록."""

    def __init__(self, ledger, held, monkeypatch, capsys):
        self.ledger, self.held, self.mp, self.capsys = ledger, held, monkeypatch, capsys
        self.sent, self.runs, self.api_down, self.telegram = [], [], False, "sent(200)"
        monkeypatch.setattr(daily, "send_telegram", self._send)
        monkeypatch.setattr(alerts, "_get", self._api)
        monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
        for k in ("GITHUB_OUTPUT", "GITHUB_STEP_SUMMARY", "GITHUB_API_URL"):
            monkeypatch.delenv(k, raising=False)

    def _send(self, text):
        self.sent.append(text)
        return self.telegram

    def _api(self, url, **params):
        if self.api_down:
            raise ConnectionError("rate limit")
        if url.endswith("/actions/workflows/daily.yml/runs"):
            return {"workflow_runs": [{"id": i, "event": r["event"], "created_at": r["created_at"],
                                       "updated_at": r["created_at"]}
                                      for i, r in enumerate(self.runs)][::-1]}
        if m := re.search(r"/actions/runs/(\d+)/jobs$", url):
            return {"jobs": [{"id": 1000 + int(m[1])}]}
        m = re.search(r"/check-runs/(\d+)/annotations$", url)
        return self.runs[int(m[1]) - 1000]["notes"]

    def batch(self, when, kind, bars=None, listed=None, fail=(), args=(), many=None):
        """when(KST)에 배치를 한 번 돌리고 그 실행이 보낸 메시지를 돌려준다. bars: 일봉이 있는 마지막 날."""
        now = dt.datetime.fromisoformat(when).replace(tzinfo=daily.KST)
        bars = bars or when[:10]
        codes = sorted(FRAMES) if listed is None else sorted(listed)
        lst = pd.DataFrame({"Code": codes, "Name": ["종목" + c for c in codes], "Market": "KOSPI"})

        def fetch(cs, start, end=None, **kw):
            r = FetchResult()
            for c in cs:
                if c in fail or c not in FRAMES:
                    r.failed[c] = "ConnectionError"
                else:
                    r.frames[c] = FRAMES[c].loc[start:bars]
            return r

        def no(*a, **k):
            raise ConnectionError

        def run(ledger, site, force, _now, schedule, event=None):
            return REAL_RUN(ledger, site, force, now, schedule, fetch_listing=lambda: lst, fetch_index=no,
                            fetch_many=many or fetch, fetch_sectors=no, event=event)
        event, schedule = kind
        self.mp.setattr(daily, "run", run)
        self.mp.setenv("GITHUB_EVENT_NAME", event)
        self.mp.setenv("SCHEDULE", schedule)
        me = {"event": event, "created_at": now.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "notes": []}
        self.runs.append(me)
        k = len(self.sent)
        self.capsys.readouterr()
        assert daily.main(["--ledger", str(self.ledger), "--site", str(self.ledger.parent / "site"), *args]) == 0
        self.out = self.capsys.readouterr().out
        me["notes"] = [{"title": t, "message": m, "annotation_level": "notice"}
                       for t, m in re.findall(r"^::notice title=([^:]+)::(.*)$", self.out, re.M)]
        return self.sent[k:]


@pytest.fixture
def w(base, tmp_path, monkeypatch, capsys):
    shutil.copytree(base[0], tmp_path / "ledger")
    return World(tmp_path / "ledger", base[1], monkeypatch, capsys)


def next_day(day, k=1):
    return str(dt.date.fromisoformat(day) + dt.timedelta(days=k))


# ---------- 언제 보내나 ----------
def test_wake_run_alerts_once_with_dates_and_retry(w):
    msgs = w.batch(f"{DAY1}T20:50", WAKE, fail=(w.held,))
    assert len(msgs) == 1 and "status=data_incomplete" in w.out
    assert w.held in msgs[0] and f"마지막 처리일 {DAY0}" in msgs[0] and f"멈춘 날짜 {DAY1}\n" in msgs[0]
    assert "다음 회차가 다시 시도" in msgs[0]
    assert (w.ledger / "last_date.txt").read_text().strip() == DAY0


def test_same_evening_is_alerted_only_once(w):
    """깨우기 → 수동 재실행 → 다음 날 새벽에 늦게 돈 예약 3번: 모두 같은 저녁이므로 한 번만."""
    dawn = next_day(DAY1)
    total = w.batch(f"{DAY1}T20:50", WAKE, fail=(w.held,))
    total += w.batch(f"{DAY1}T22:00", WAKE, fail=(w.held,))
    for at, kind in (("02:55", CRON1), ("04:13", CRON1), ("04:56", LAST)):
        total += w.batch(f"{dawn}T{at}", kind, bars=DAY1, fail=(w.held,))
    assert len(total) == 1
    assert len(w.batch(f"{DAY2}T20:50", WAKE, fail=(w.held,))) == 1        # 다음 날 저녁에도 멈춰 있으면 다시 한 번


def test_last_schedule_alerts_when_wake_run_did_not(w):
    """깨우기가 아예 안 돈 날(12-15처럼): 앞 예약은 조용하고 마지막 예약이 알린다."""
    dawn = next_day(DAY1)
    assert not w.batch(f"{dawn}T02:55", CRON1, bars=DAY1, fail=(w.held,))
    msgs = w.batch(f"{dawn}T04:56", LAST, bars=DAY1, fail=(w.held,))
    assert len(msgs) == 1 and f"멈춘 날짜 {DAY1}\n" in msgs[0] and "다음 평일 저녁 회차가 다시 시도" in msgs[0]


def test_schedule_delayed_into_the_next_afternoon_still_belongs_to_the_previous_evening(w):
    """12-16 실측처럼 마지막 예약이 다음 날 14:53에 돌면 전날 저녁 알림이다. 그날 저녁 알림은 따로 간다."""
    noon = next_day(DAY1)
    assert len(w.batch(f"{noon}T14:53", LAST, bars=DAY1, fail=(w.held,))) == 1
    assert not w.batch(f"{noon}T15:10", WAKE, bars=DAY1, fail=(w.held,))
    assert len(w.batch(f"{noon}T20:50", WAKE, fail=(w.held,))) == 1


@pytest.mark.parametrize("broken", ["api", "telegram"])
def test_alert_is_repeated_when_the_first_one_is_not_confirmed(w, broken):
    if broken == "telegram":
        w.telegram = "failed(ConnectTimeout)"
    w.batch(f"{DAY1}T20:50", WAKE, fail=(w.held,))
    w.api_down = broken == "api"
    assert len(w.batch(f"{DAY1}T23:11", LAST, fail=(w.held,))) == 1


@pytest.mark.parametrize("kind", [WAKE, LAST])
def test_no_alert_when_already_processed_or_holiday(w, kind):
    few = sorted(FRAMES)[:40]                                              # 목록까지 일부만 온 날이어도 조용해야 한다
    for listed in (None, few):
        assert not w.batch(f"{DAY0}T23:11", kind, listed=listed, fail=set(few) - {few[0]})
        assert "status=already_done" in w.out
        assert not w.batch(f"{DAY1}T20:50", kind, bars=DAY0, listed=listed, fail=set(few) - {few[0]})     # 휴장: 새 일봉 없음
        assert "status=already_done" in w.out


def test_normal_wake_run_sends_only_the_summary(w):
    msgs = w.batch(f"{DAY1}T20:50", WAKE)
    assert len(msgs) == 1 and msgs[0].startswith("[trend-following 모의]") and "멈춤" not in msgs[0]


def test_no_telegram_option_and_local_run_stay_silent(w):
    assert not w.batch(f"{DAY1}T20:50", WAKE, fail=(w.held,), args=["--no-telegram"])
    assert not w.batch(f"{DAY1}T20:50", ("", ""), fail=(w.held,))
    assert not w.batch(f"{DAY1}T20:50", ("push", ""), fail=(w.held,), args=["--force"])


# ---------- 이미 보냈는지 확인 ----------
def api(monkeypatch, runs):
    """runs: 최신 순 [(event, 만든 때, 마지막 갱신, [(제목, 문구)])]. 부른 주소를 돌려준다."""
    calls = []

    def get(url, **params):
        calls.append(url)
        if url.endswith("/runs"):
            assert params["per_page"] >= 20
            return {"workflow_runs": [{"id": i, "event": e, "created_at": a, "updated_at": b}
                                      for i, (e, a, b, _) in enumerate(runs)][:params["per_page"]]}
        i = int(re.search(r"/(?:runs|check-runs)/(\d+)/", url)[1])
        if url.endswith("/jobs"):
            assert params["filter"] == "all"                               # 다시 돌린 실행의 앞 시도도 본다
            return {"jobs": [{"id": i, "conclusion": "success"}, {"id": 999, "conclusion": "skipped"}]}
        return [{"title": t, "message": m} for t, m in runs[i][3]]
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setattr(alerts, "_get", get)
    return calls


EVE = ("2026-12-24T11:50:56Z", "2026-12-24T12:04:40Z")                     # 12-24 20:50 KST
DAWN = ("2026-12-24T19:56:34Z", "2026-12-24T19:57:51Z")                    # 12-25 04:56 KST


@pytest.mark.parametrize("notes", [[], [("", "2026-12-24")], [("other", "2026-12-24")], [("stop-alert", "2026-12-23")],
                                   [("", "Node.js 20 is deprecated.")]])
def test_other_annotations_do_not_count_as_sent(monkeypatch, notes):
    api(monkeypatch, [("workflow_dispatch", *EVE, notes)])
    assert alerts.already_sent("2026-12-24") is False


def test_mark_is_found_behind_later_runs_without_extra_calls(monkeypatch):
    mark = [("", "Node.js 20 is deprecated."), ("stop-alert", "2026-12-24")]
    calls = api(monkeypatch, [("push", *DAWN, []), ("schedule", *DAWN, []), ("schedule", *DAWN, []), ("workflow_dispatch", *EVE, mark),
                              ("schedule", "2026-12-23T19:55:09Z", "2026-12-23T19:55:53Z", [])])
    assert alerts.already_sent("2026-12-24") is True
    assert alerts.already_sent("2026-12-25") is False
    assert not [u for u in calls if "/runs/0/" in u or "/runs/4/" in u or "/999/" in u]     # push·다른 날·건너뛴 job은 묻지 않는다


@pytest.mark.parametrize("made, done", [("2026-12-24T11:04:30Z", "2026-12-24T11:07:00Z"),      # 20:04:30에 만들어져 20:06에 배치
                                        ("2026-12-23T11:50:54Z", "2026-12-24T11:58:00Z")])     # 전날 실행을 다시 돌림
def test_mark_is_found_when_the_run_was_created_before_this_evening(monkeypatch, made, done):
    api(monkeypatch, [("workflow_dispatch", made, done, [("stop-alert", "2026-12-24")])])
    assert alerts.already_sent("2026-12-24") is True


# ---------- 메시지의 날짜 ----------
def test_message_names_every_missed_trading_day(w):
    msg, = w.batch(f"{DAY2}T20:50", WAKE, fail=(w.held,))
    assert f"마지막 처리일 {DAY0}" in msg and f"멈춘 날짜 {DAY2}({DAY1}부터 2거래일 처리 못 함)" in msg


def test_message_excludes_the_unfinished_day(w):
    msg, = w.batch(f"{DAY2}T15:00", WAKE, fail=(w.held,))
    assert f"멈춘 날짜 {DAY1}\n" in msg


def test_message_when_nothing_can_be_fetched(w):
    msg, = w.batch(f"{DAY1}T20:50", WAKE, fail=set(FRAMES))
    assert f"멈춘 날짜 {DAY1}(휴장일인지 확인 못 함)" in msg


def test_message_when_recalculating_a_processed_day(w):
    msg, = w.batch(f"{DAY0}T21:30", WAKE, fail=(w.held,), args=["--force"])
    assert f"멈춘 날짜 {DAY0}(이미 처리한 날의 재계산)" in msg
    assert "회차가 다시 시도" not in msg and "풀리면 요약이 옴" not in msg and "force로 다시 실행" in msg
    assert not w.batch(f"{DAY0}T23:11", LAST) and "status=already_done" in w.out      # 다음 회차는 실제로 건너뛴다


def test_forced_run_on_an_unprocessed_day_still_promises_a_retry(w):
    msg, = w.batch(f"{DAY1}T20:50", WAKE, fail=(w.held,), args=["--force"])
    assert "다음 회차가 다시 시도(풀리면 요약이 옴)" in msg and "force로 다시 실행" not in msg


@pytest.mark.parametrize("at, day", [("2026-12-24T20:04", "2026-12-23"), ("2026-12-24T20:05", "2026-12-24"),
                                     ("2026-12-25T04:56", "2026-12-24"), ("2026-12-25T14:53", "2026-12-24")])
def test_batch_day_changes_at_2005(at, day):
    assert alerts.batch_day(dt.datetime.fromisoformat(at).replace(tzinfo=daily.KST)) == day
    assert alerts.batch_day(dt.datetime.fromisoformat(at + "+09:00").astimezone(dt.timezone.utc)) == day


# ---------- 상장목록이 일부만 온 날 ----------
def shorter(n):
    return sorted(FRAMES)[:len(FRAMES) - n]


def test_partial_listing_stops_the_day_and_recovers_without_losing_entries(w, base, tmp_path):
    shutil.copytree(base[0], tmp_path / "normal")
    run_day(tmp_path / "normal", DAY1)                                                   # 문제 없던 장부
    files = {f: f.read_bytes() for f in w.ledger.rglob("*") if f.is_file()}
    msg, = w.batch(f"{DAY1}T20:50", WAKE, listed=shorter(40))
    assert "80개에서 40개로 줄어듦" in msg and f"멈춘 날짜 {DAY1}\n" in msg and "다음 회차가 다시 시도" in msg
    assert files == {f: f.read_bytes() for f in w.ledger.rglob("*") if f.is_file()}      # 장부는 그대로
    w.batch(f"{DAY1}T23:11", LAST)                                                       # 목록이 제대로 오면 이어서 처리
    assert "status=processed" in w.out
    for f in ("A/trades.csv", "A/nav.csv", "C/trades.csv", "C/nav.csv", "universe.csv"):
        assert (w.ledger / f).read_bytes() == (tmp_path / "normal" / f).read_bytes()


def test_force_accepts_a_shorter_listing_with_a_warning_but_not_an_empty_one(w):
    msg, = w.batch(f"{DAY1}T20:50", WAKE, listed=(), args=["--force"])
    assert "80개에서 0개로 줄어듦" in msg
    msg, = w.batch(f"{DAY1}T21:30", WAKE, listed=shorter(40), args=["--force"])
    assert "status=processed" in w.out and "80개에서 40개로 줄었지만 force 실행이라 처리함" in msg


def test_empty_listing_is_a_stop_not_a_crash(w):
    msg, = w.batch(f"{DAY1}T20:50", WAKE, listed=())
    assert "80개에서 0개로 줄어듦" in msg


@pytest.mark.parametrize("before, now_n, stops", [(2538, 2488, False), (2538, 2487, True), (2532, 2538, False),
                                                  (100, 71, False), (100, 70, True), (None, 40, False)])
def test_listing_drop_threshold(w, before, now_n, stops):
    """2%를 넘고 30개 이상 줄 때만 멈춘다. 2,538개 기준 50개(1.97%)는 통과, 51개(2.01%)는 멈춤."""
    f = w.ledger / "summary.json"
    if before is None:
        f.unlink()
    else:
        f.write_text(json.dumps({**json.loads(f.read_text(encoding="utf-8")), "universe": before}), encoding="utf-8")

    class FullFetch(Exception):
        pass

    def many(cs, start, end=None, **kw):
        if len(cs) > 1:
            raise FullFetch                                                # 감소 판정을 통과해 전 종목 수집까지 감
        r = FetchResult()
        r.frames[cs[0]] = pd.DataFrame(1.0, index=DATES[DATES <= DAY1], columns=PRICE_COLS)
        return r
    kw = dict(listed=[f"{i:05d}0" for i in range(1, now_n + 1)], many=many)
    if stops:
        assert "줄어듦" in w.batch(f"{DAY1}T20:50", WAKE, **kw)[0]
    else:
        with pytest.raises(FullFetch):
            w.batch(f"{DAY1}T20:50", WAKE, **kw)


BROKEN = {"conflict": b'<<<<<<< HEAD\n{"universe": 80}', "empty": b"", "bytes": b"\xff\xfe{", "list": b"[]", "no_key": b"{}",
          "null": b'{"universe": null}', "text": b'{"universe": "80"}'}


@pytest.mark.parametrize("raw", BROKEN.values(), ids=BROKEN.keys())
def test_broken_summary_does_not_crash_and_still_detects_a_short_listing(w, raw):
    (w.ledger / "summary.json").write_bytes(raw)
    msg, = w.batch(f"{DAY1}T20:50", WAKE, listed=shorter(40))              # universe.csv의 80개와 비교한다
    assert "80개에서 40개로 줄어듦" in msg


@pytest.mark.parametrize("has_universe", [True, False])
def test_broken_summary_is_reported_and_rewritten(w, has_universe):
    (w.ledger / "summary.json").write_bytes(BROKEN["conflict"])
    if not has_universe:
        (w.ledger / "universe.csv").unlink()
    msg, = w.batch(f"{DAY1}T20:50", WAKE)
    assert "status=processed" in w.out
    assert "summary.json을 읽지 못함" in msg and ("universe.csv로 비교함" if has_universe else "확인 못 함") in msg
    assert json.loads((w.ledger / "summary.json").read_text(encoding="utf-8"))["universe"] == len(FRAMES)
    msg, = w.batch(f"{DAY2}T20:50", WAKE)
    assert "summary.json" not in msg                                       # 다음 날에는 경고가 없다


def test_universe_file_count_leaves_out_stocks_that_already_left(w):
    w.batch(f"{DAY1}T20:50", WAKE, listed=shorter(10))
    (w.ledger / "summary.json").write_bytes(b"{")
    msg, = w.batch(f"{DAY2}T20:50", WAKE, listed=shorter(45))
    assert "70개에서 35개로 줄어듦" in msg
