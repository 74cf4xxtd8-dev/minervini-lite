"""재현 시험: 거래가 장부에서 경고 없이 사라지는 문제(2번 묶음). 합성 데이터만 쓴다.

지금 엔진에서는 '재현' 시험이 실패하고 '보호' 시험은 통과한다. 엔진 PR에서 tests/ 로 옮겨 쓴다.
고치는 방법은 정하지 않는다. 장부가 틀린 채로 저장되지 않는지만 본다.
이 시험이 모두 통과해도 충분하지 않다: 목록 밖 종목의 신규 진입 금지, 보유 소실 감지, C 계좌, 일봉이 아예 없는
종목의 평가액은 여기서 보지 않는다(작업 지시서 5절).
"""
import datetime as dt
import shutil

import numpy as np
import pandas as pd
import pytest

from minervini import daily
from minervini.collect import PRICE_COLS, FetchResult

N, N_CODES = 460, 80                     # 80종목 중 1종목 실패 = 1.25% (< 허용 2%)
DATES = pd.bdate_range(end="2027-03-31", periods=N)
DAY0, DAY1 = (str(DATES[k].date()) for k in (-8, -7))


def make_frames():
    out = {}
    for seed, base, m in ((0, 1, 40), (3, 100, 40)):
        rng = np.random.default_rng(seed)
        for k in range(m):
            c = 5000 * np.exp(np.cumsum((0.0025 if k % 2 == 0 else 0.0005) + 0.018 * rng.standard_normal(N)))
            v = rng.integers(5e5, 2e6, N) * np.where(rng.random(N) < 0.15, 3, 1)
            out[f"{k + base:05d}0"] = pd.DataFrame({"Open": c * 0.998, "High": c * 1.012, "Low": c * 0.988, "Close": c,
                                                    "Volume": v}, index=DATES)
    assert len(out) == N_CODES
    return out


FRAMES = make_frames()


def run_day(ledger, day, listed=None, fail=(), empty=(), ends=None):
    """day의 정규 배치(20:41)를 돌린다. listed: 상장목록 종목, ends: {종목: 데이터 마지막 날}."""
    codes = sorted(FRAMES) if listed is None else sorted(listed)
    lst = pd.DataFrame({"Code": codes, "Name": ["종목" + c for c in codes], "Market": "KOSPI"})

    def many(cs, start, end=None, **kw):
        r = FetchResult()
        for c in cs:
            if c in fail:
                r.failed[c] = "ConnectionError"
            elif c in empty:
                r.frames[c] = pd.DataFrame(columns=PRICE_COLS)
            else:
                r.frames[c] = FRAMES[c].loc[start:(ends or {}).get(c, day)]
        return r

    def unavailable(*a, **k):
        raise ConnectionError
    now = dt.datetime.fromisoformat(day + "T20:41").replace(tzinfo=daily.KST)
    return daily.run(ledger, ledger / "site", False, now, None, fetch_listing=lambda: lst, fetch_index=unavailable,
                     fetch_many=many, fetch_sectors=unavailable)


def trades(ledger, acc="A"):
    return pd.read_csv(ledger / acc / "trades.csv", dtype={"code": str})


@pytest.fixture(scope="module")
def base(tmp_path_factory):
    """DAY0까지 정상 처리한 장부와, 거기서 고른 보유 종목 하나·청산만 있는 종목 하나."""
    led = tmp_path_factory.mktemp("base") / "ledger"
    assert run_day(led, DAY0)["status"] == "processed"
    t = trades(led)
    held = set(t[t.status == "open"].code)
    done = set(t[t.status == "closed"].code) - held
    for acc in ("C",):
        done -= set(trades(led, acc).code)
        held -= set(trades(led, acc).code)
    assert held and done
    return led, sorted(held)[0], sorted(done)[0]


@pytest.fixture
def ledger(base, tmp_path):
    shutil.copytree(base[0], tmp_path / "ledger")
    return tmp_path / "ledger"


def rows(ledger, code):
    t = trades(ledger)
    return t[t.code == code]


def entries(ledger, code):
    """청산 여부와 상관없이 바뀌면 안 되는 값."""
    return rows(ledger, code)[["entry_date", "entry_px", "amount"]].sort_values("entry_date").to_csv(index=False)


def check_nav(ledger, old_nav):
    """과거 평가액이 그대로이고, 마지막 날 보유 수가 거래 목록과 맞는지."""
    nav = pd.read_csv(ledger / "A" / "nav.csv")
    pd.testing.assert_frame_equal(nav.iloc[: len(old_nav)].reset_index(drop=True), old_nav)
    assert nav["n_open"].iloc[-1] == (trades(ledger).status == "open").sum()


# ---------- 재현: 지금 엔진에서 실패한다 ----------
@pytest.mark.parametrize("how", ["fail", "empty"])
def test_held_stock_fetch_problem_does_not_drop_the_trade(base, ledger, how):
    """보유 종목 하나의 일봉을 못 받거나 빈 표가 오면: 그날은 멈추고 장부를 그대로 두어 다음 회차가 다시 처리하게 한다."""
    held = base[1]
    before = (ledger / "A" / "trades.csv").read_text(encoding="utf-8")
    out = run_day(ledger, DAY1, **{how: (held,)})
    assert out["status"] == "data_incomplete" and held in out["message"]
    assert (ledger / "last_date.txt").read_text().strip() == DAY0
    assert (ledger / "A" / "trades.csv").read_text(encoding="utf-8") == before


def test_delisted_held_stock_stays_in_ledger_with_warning(base, ledger):
    held = base[1]
    before, old_nav = entries(ledger, held), pd.read_csv(ledger / "A" / "nav.csv")
    out = run_day(ledger, DAY1, listed=set(FRAMES) - {held}, ends={held: DAY0})
    assert out["status"] == "processed"
    assert entries(ledger, held) == before
    check_nav(ledger, old_nav)
    assert any(held in w or "종목" + held in w for w in out["ctx"]["warnings"])


def test_delisted_closed_trade_and_past_nav_do_not_change(base, ledger):
    done = base[2]
    old_rows = rows(ledger, done).to_csv(index=False)
    old_nav = pd.read_csv(ledger / "A" / "nav.csv")
    out = run_day(ledger, DAY1, listed=set(FRAMES) - {done}, ends={done: DAY0})
    assert out["status"] == "processed"
    assert rows(ledger, done).to_csv(index=False) == old_rows
    check_nav(ledger, old_nav)


def test_delisted_stock_without_any_data_does_not_block_batch_forever(base, ledger):
    """목록에서도 빠지고 일봉도 더는 안 오는 종목: 배치는 계속 돌고 거래 기록은 남는다."""
    held = base[1]
    before = len(rows(ledger, held))
    out = run_day(ledger, DAY1, listed=set(FRAMES) - {held}, empty=(held,))
    assert out["status"] == "processed"
    assert len(rows(ledger, held)) == before


# ---------- 보호: 지금도 통과하고, 고친 뒤에도 통과해야 한다 ----------
def test_unrelated_fetch_failure_is_still_tolerated(base, ledger):
    used = set(trades(ledger, "A").code) | set(trades(ledger, "C").code)
    other = sorted(set(FRAMES) - used)[0]
    assert run_day(ledger, DAY1, fail=(other,))["status"] == "processed"


def test_normal_day_keeps_past_records(base, ledger):
    old_nav = pd.read_csv(ledger / "A" / "nav.csv")
    out = run_day(ledger, DAY1)
    assert out["status"] == "processed"
    check_nav(ledger, old_nav)
