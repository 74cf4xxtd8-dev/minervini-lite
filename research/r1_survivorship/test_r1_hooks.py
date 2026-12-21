"""R1 처리 규칙 고리의 작은 합성 데이터 시험(사후 추가, 독립 검토 4). 연구 폴더 안에서만 돈다.

python -m pytest research/r1_survivorship -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r1  # noqa: E402
from r1 import K, Panel, path_a  # noqa: E402

N = 300
ENTRY = 10


def panel(rows: dict, n: int = N) -> Panel:
    """종목 X(시험 대상) + 종목 Y(배경). rows: {행: (o, h, l, c, v)}로 X의 기본값(100, 거래 있음)을 덮는다.
    값이 None이면 그 행부터 데이터 없음(상장폐지)."""
    idx = pd.Index([str(d.date()) for d in pd.bdate_range("2020-01-01", periods=n)])
    base = np.full((n, 2), 100.0)
    o, h, l, c = (base.copy() for _ in range(4))
    h += 1.0
    l -= 1.0
    v = np.full((n, 2), 1000.0)
    for q, val in rows.items():
        if val is None:
            for x in (o, h, l, c, v):
                x[q:, 0] = np.nan
            continue
        o[q, 0], h[q, 0], l[q, 0], c[q, 0], v[q, 0] = val
    df = lambda x: pd.DataFrame(x, index=idx, columns=["000010", "000020"])  # noqa: E731
    return Panel(df(o), df(h), df(l), df(c), df(v))


def run(rows: dict, delisted=frozenset(), jump_on=True, n: int = N):
    ctx = r1.make_ctx(panel(rows, n), set(delisted))
    hook = r1.make_hook(ctx, jump_on)
    t = path_a(ctx.a_x, 0, "000010", ENTRY, 50.0, True)
    t = hook(t, 0)
    raw = path_a(ctx.a_raw, 0, "000010", ENTRY, 50.0, True)
    return t, raw


def halt(q0, q1, close=100.0, zero_ohl=True):
    x = 0.0 if zero_ohl else close
    return {q: (x, x, x, close, 0.0) for q in range(q0, q1 + 1)}


def test_post_halt_gap_down_stop_sells_at_resume_open():
    rows = halt(11, 13)
    rows[14] = (80.0, 83.0, 78.0, 82.0, 1000.0)
    t, raw = run(rows)
    assert raw.exit_idx == 11 and raw.reason == "stop"          # 엔진 그대로: 정지일 저가 0 → 가짜 손절
    assert (t.exit_idx, t.reason) == (14, "stop")
    assert t.exit_px == 80.0                                      # min(재개일 시가, 손절가 92)


def test_time_limit_reached_during_halt_sells_at_resume_open():
    max_q = ENTRY + K.MAX_HOLD
    rows = halt(max_q - 5, max_q + 10)
    rows[max_q + 11] = (105.0, 106.0, 104.0, 105.0, 1000.0)
    t, _ = run(rows)
    assert t.reason == "time_resume"
    assert t.exit_idx == max_q + 11 and t.exit_px == 105.0


def test_time_limit_during_halt_without_resume():
    max_q = ENTRY + K.MAX_HOLD
    rows = halt(max_q - 5, N - 1)
    t, _ = run(rows)
    assert t.reason == "time_halted" and t.exit_idx == max_q - 6
    t2, _ = run(rows, delisted={"000010"})
    assert t2.reason == "delist"


def test_delisting_exit_at_last_trade_close():
    rows = {q: (95.0, 96.0, 94.0, 95.0, 1000.0) for q in range(50, 61)}
    rows[61] = None
    t, _ = run(rows, delisted={"000010"})
    assert t.status == "closed" and t.reason == "delist"
    assert t.exit_idx == 60 and t.exit_px == 95.0
    t_listed, _ = run(rows)                                       # 상장폐지 아님: 120일 한도에서 '정지 상태로 끝'
    assert t_listed.reason == "time_halted" and t_listed.exit_idx == 60


def test_delisting_exit_when_trade_still_open_at_data_end():
    rows = {q: (95.0, 96.0, 94.0, 95.0, 1000.0) for q in range(50, 61)}
    rows[61] = None
    t, raw = run(rows, delisted={"000010"}, n=100)                # 120일 한도 전에 표가 끝남 → 엔진은 열린 거래
    assert raw.status == "open"
    assert (t.status, t.reason, t.exit_idx, t.exit_px) == ("closed", "delist", 60, 95.0)
    t_listed, _ = run(rows, n=100)
    assert t_listed.status == "open"


def test_delisting_exit_skips_trailing_halt_rows():
    rows = {q: (95.0, 96.0, 94.0, 95.0, 1000.0) for q in range(50, 56)}
    rows.update(halt(56, 60, close=95.0))
    rows[61] = None
    t, raw = run(rows, delisted={"000010"})
    assert (t.reason, t.exit_idx, t.exit_px) == ("delist", 55, 95.0)
    assert raw.reason == "stop" and raw.exit_idx == 56            # 엔진 그대로는 정지일에 가짜 손절


def test_jump_exit_uses_previous_valid_close():
    rows = halt(20, 25)
    rows[19] = (110.0, 111.0, 109.0, 110.0, 1000.0)
    rows[26] = (20.0, 21.0, 19.0, 20.0, 1000.0)                   # 감자 미수정 의심 −82%
    t, _ = run(rows)
    assert t.reason == "jump" and t.exit_idx == 26
    assert t.exit_px == 110.0                                     # 사건일 시가(20)가 아니라 직전 유효 종가
    off, _ = run(rows, jump_on=False)
    assert off.reason == "stop" and off.exit_px == 20.0           # 거름을 끄면 재개일 시가 손절


def test_jump_blocks_signals_around_event():
    rows = halt(100, 101)
    rows[102] = (200.0, 201.0, 199.0, 200.0, 1000.0)
    ctx = r1.make_ctx(panel(rows), set())
    assert [int(e) for e in ctx.events[0]] == [102]
    ctx.f.first_a.iloc[:, :] = True                               # 모든 날 신호가 있다고 두고 지워지는 범위만 본다
    f3 = r1.block_features(ctx, 20)
    m = f3.first_a.values[:, 0]
    assert not m[82:123].any() and m[81] and m[123]
