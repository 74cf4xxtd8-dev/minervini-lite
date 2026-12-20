import datetime as dt

import numpy as np
import pandas as pd
import pytest

from minervini import config as K
from minervini import daily
from minervini.collect import FetchResult
from minervini.indicators import Panel, compute
from minervini.portfolio import max_drawdown, nav_series, replay
from minervini.trades import Arrays, Trade, path_a, path_c


def arr(o, h, l, c, m50=None):
    n = len(c)
    f = lambda x: np.array(x, dtype=float).reshape(n, 1)
    return Arrays(o=f(o), h=f(h), l=f(l), c=f(c), m50=f(m50 if m50 is not None else [0] * n))


# ---------- 거래 경로 A ----------
def test_a_stop_at_stop_price():
    a = arr(o=[100, 95], h=[100, 96], l=[100, 91], c=[100, 93])
    t = path_a(a, 0, "X", 0, 90, True)
    assert (t.status, t.exit_idx, t.exit_px, t.reason) == ("closed", 1, 92.0, "stop")
    assert t.ret == pytest.approx(-0.08 - K.COST)


def test_a_gap_down_fills_at_open():
    a = arr(o=[100, 90], h=[100, 91], l=[100, 89], c=[100, 90])
    t = path_a(a, 0, "X", 0, 90, True)
    assert t.exit_px == 90.0


def test_a_half_then_breakeven():
    a = arr(o=[100, 101, 104], h=[100, 113, 105], l=[100, 100.5, 99], c=[100, 110, 100])
    t = path_a(a, 0, "X", 0, 90, True)
    assert t.half_idx == 1 and t.r1 == pytest.approx(0.12)
    assert (t.exit_idx, t.exit_px, t.reason) == (2, 100.0, "breakeven")
    assert t.ret == pytest.approx(0.5 * 0.12 + 0.5 * 0.0 - K.COST)


def test_a_half_then_ma50_exit():
    a = arr(o=[100, 101, 110, 108], h=[100, 113, 112, 109], l=[100, 100.5, 107, 104], c=[100, 111, 109, 105],
            m50=[0, 0, 100, 106])
    t = path_a(a, 0, "X", 0, 90, True)
    assert (t.exit_idx, t.exit_px, t.reason) == (3, 105.0, "ma50")


def test_a_time_exit_and_open():
    n = K.MAX_HOLD + 3
    flat = [100.0] * n
    a = arr(o=flat, h=[101.0] * n, l=[99.0] * n, c=flat)
    t = path_a(a, 0, "X", 0, 90, True)
    assert (t.status, t.exit_idx, t.reason) == ("closed", K.MAX_HOLD, "time")
    short = arr(o=flat[:10], h=[101.0] * 10, l=[99.0] * 10, c=flat[:10])
    t2 = path_a(short, 0, "X", 0, 90, True)
    assert t2.status == "open" and t2.last_idx == 9


# ---------- 거래 경로 C ----------
def test_c_no_fill_when_gap_above_pivot_or_not_reached():
    a = arr(o=[95, 101], h=[96, 103], l=[94, 100], c=[95, 102])
    assert path_c(a, 0, "X", 0, pivot=100, rs=90, gate=True) is None          # 101 > 100.5
    b = arr(o=[95, 96], h=[96, 99], l=[94, 95], c=[95, 98])
    assert path_c(b, 0, "X", 0, pivot=100, rs=90, gate=True) is None          # 고가 < 피봇


def test_c_fill_price_and_entry_day_rules():
    a = arr(o=[95, 97, 101], h=[96, 102, 103], l=[94, 96, 100], c=[95, 101, 102])
    t = path_c(a, 0, "X", 0, pivot=100, rs=90, gate=True)
    assert t.entry_idx == 1 and t.entry_px == 100.0 and t.status == "open"
    # 시가가 피봇~피봇+0.5% 사이면 시가에 체결
    b = arr(o=[95, 100.3, 101], h=[96, 102, 103], l=[94, 99, 100], c=[95, 101, 102])
    assert path_c(b, 0, "X", 0, pivot=100, rs=90, gate=True).entry_px == pytest.approx(100.3)
    # 체결일 종가가 -8% 이하면 체결일 손절
    c = arr(o=[95, 97], h=[96, 100.5], l=[94, 90], c=[95, 91])
    t = path_c(c, 0, "X", 0, pivot=100, rs=90, gate=True)
    assert (t.reason, t.exit_px) == ("entry_day_stop", 91.0)
    # 체결일 고가가 +12% 이상이면 절반 익절(+12%), 스톱은 본전
    d = arr(o=[95, 99, 110], h=[96, 113, 111], l=[94, 98, 105], c=[95, 110, 108])
    t = path_c(d, 0, "X", 0, pivot=100, rs=90, gate=True)
    assert t.half_idx == 1 and t.r1 == pytest.approx(0.12) and t.stop == 100.0


# ---------- 포트폴리오 ----------
def closed_trade(code, entry, exit_, ret, gate=True, rs=50.0):
    t = Trade("A", code, entry, entry, 100.0, rs, gate, status="closed", exit_idx=exit_, exit_px=100 * (1 + ret + K.COST),
              reason="time")
    return t


def test_sizing_switches_to_big_after_20_good_closes():
    trades = [closed_trade(f"W{i:02d}", i * 2, i * 2 + 1, 0.05) for i in range(20)]
    nxt = closed_trade("NEXT", 100, 101, 0.0)
    res = replay(trades + [nxt], 0, capital=1000.0)
    sizes = [p.size for p in res.positions]
    assert sizes[:20] == [K.SIZE_SMALL] * 20 and sizes[-1] == K.SIZE_BIG


def test_gate_maxpos_duplicates():
    opens = [Trade("A", f"S{i}", 0, 0, 100.0, 90 - i, True) for i in range(25)]
    res = replay(opens, 0, capital=1000.0)
    assert len(res.positions) == K.MAX_POS                      # 20종목 상한
    assert all(p.size == K.SIZE_SMALL for p in res.positions)
    shut = [Trade("A", "G", 0, 0, 100.0, 90, False)]
    assert replay(shut, 0).positions == []                      # 게이트 닫힘
    dup = [Trade("A", "D", 0, 0, 100.0, 90, True), Trade("A", "D", 1, 1, 100.0, 90, True)]
    assert len(replay(dup, 0).positions) == 2                   # 기본: 백테스트처럼 추가 포지션 허용
    assert len(replay(dup, 0, allow_duplicates=False).positions) == 1


def test_nav_series_and_mdd():
    t = Trade("A", "X", 0, 0, 100.0, 90, True, status="closed", exit_idx=2, exit_px=110.0, reason="time")
    res = replay([t], 0, capital=1000.0)
    close = np.array([[100.0], [90.0], [110.0]])
    rows = nav_series(res, close, {"X": 0}, 0, 3, capital=1000.0)
    amt = 1000.0 * K.SIZE_SMALL
    assert rows[1]["nav"] == pytest.approx(1000 + amt * (-0.10 - K.COST))
    assert rows[2]["nav"] == pytest.approx(1000 + amt * (0.10 - K.COST))
    assert max_drawdown([100, 120, 90, 130]) == pytest.approx(-0.25)


# ---------- 지표 ----------
def synthetic_panel(n=330, breakout=300, codes=("X", "Y")):
    dates = pd.bdate_range("2025-06-02", periods=n).strftime("%Y-%m-%d")
    cols = {}
    for k, code in enumerate(codes):
        base = np.linspace(10000, 13000, n) * (1 + 0.1 * k)
        c = base.copy()
        v = np.full(n, 1e7)
        if code == "X":
            c[breakout] = c[breakout - 1] * 1.06
            c[breakout + 1:] = c[breakout] * np.linspace(1.0, 1.05, n - breakout - 1)
            v[breakout] = 4e7
            v[breakout + 1] = 4e7
        cols[code] = (c * 0.995, c * 1.005, c * 0.99, c, v)
    mk = lambda i: pd.DataFrame({code: cols[code][i] for code in codes}, index=dates)
    return Panel(mk(0), mk(1), mk(2), mk(3), mk(4))


def test_first_breakout_signal_once():
    p = synthetic_panel()
    f = compute(p)
    fa = f.first_a["X"]
    assert bool(fa.iloc[300]) is True
    assert not fa.iloc[301:321].any()                            # 20일 안 재신호 없음
    assert 0 <= f.breadth.iloc[-1] <= 1


# ---------- 전체 흐름(가짜 데이터) ----------
def test_daily_run_end_to_end(tmp_path):
    n = 400
    dates = pd.bdate_range("2025-07-01", periods=n)
    rng = np.random.default_rng(0)
    frames = {}
    codes = [f"{i:05d}0" for i in range(1, 41)]
    for k, code in enumerate(codes):
        drift = 0.0015 if k % 2 == 0 else -0.0005
        c = 5000 * np.exp(np.cumsum(drift + 0.02 * rng.standard_normal(n)))
        frames[code] = pd.DataFrame({"Open": c * 0.995, "High": c * 1.02, "Low": c * 0.98, "Close": c,
                                     "Volume": rng.integers(5e5, 2e6, n)}, index=dates)
    listing = pd.DataFrame({"Code": codes, "Name": [f"종목{i}" for i in range(40)], "Market": "KOSPI"})

    def fake_many(cs, start, end=None, **kw):
        r = FetchResult()
        for c in cs:
            r.frames[c] = frames[c]
        return r

    idx = pd.DataFrame({"Close": np.linspace(2500, 2600, n), "Volume": 1e6}, index=dates)
    now = dt.datetime(2027, 1, 30, 20, 0, tzinfo=daily.KST)
    sectors = pd.Series({c: f"업종{k % 3}" for k, c in enumerate(codes)})
    kw = dict(fetch_listing=lambda: listing, fetch_index=lambda s, st: idx, fetch_many=fake_many,
              fetch_sectors=lambda: sectors)
    out = daily.run(tmp_path / "ledger", tmp_path / "site", False, now, None, **kw)
    assert out["status"] == "processed"
    page = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert page.startswith("<!doctype html>") and "그룹 현황" in page
    assert out["ctx"]["groups"]["error"] is None
    assert (tmp_path / "ledger" / "groups" / "sectors.csv").exists()
    assert (tmp_path / "ledger" / "groups" / "tags.csv").exists()
    for acc in ("A", "C"):
        assert (tmp_path / "ledger" / acc / "nav.csv").exists()
    assert (tmp_path / "ledger" / "last_date.txt").read_text().strip() == out["as_of"]
    again = daily.run(tmp_path / "ledger", tmp_path / "site", False, now, None, **kw)
    assert again["status"] == "already_done"
    assert "[trend-following 모의]" in out["telegram"]

    # 업종 목록을 못 받아도 배치는 처리되고 그룹 기록만 비거나 '정보 없음'으로 남는다
    def boom():
        raise ConnectionError("x")
    out2 = daily.run(tmp_path / "l2", tmp_path / "s2", False, now, None, **{**kw, "fetch_sectors": boom})
    assert out2["status"] == "processed" and "업종 목록 실패" in out2["ctx"]["groups"]["error"]

    # 오늘 상장목록이 캐시에 아직 없어 최근 목록을 쓴 날은 경고로 남긴다
    lst2 = listing.copy()
    lst2.attrs["fallback"] = "FDR 목록 실패(HTTPError) → 2027-01-29 목록 사용"
    out3 = daily.run(tmp_path / "l3", tmp_path / "s3", False, now, None, **{**kw, "fetch_listing": lambda: lst2})
    assert out3["status"] == "processed"
    assert any("2027-01-29 목록 사용" in w for w in out3["ctx"]["warnings"])


def test_daily_skips_incomplete_data(tmp_path):
    listing = pd.DataFrame({"Code": ["000010", "000020"], "Name": ["a", "b"], "Market": "KOSPI"})

    def failing(cs, start, end=None, **kw):
        r = FetchResult()
        r.failed = {c: "boom" for c in cs}
        return r
    out = daily.run(tmp_path / "l", tmp_path / "s", False, dt.datetime(2026, 12, 2, 18, 13, tzinfo=daily.KST),
                    daily.LAST_SCHEDULE, fetch_listing=lambda: listing, fetch_index=None, fetch_many=failing)
    assert out["status"] == "data_incomplete" and out["notify"] is True
    assert not (tmp_path / "l" / "last_date.txt").exists()



def test_last_schedule_matches_workflow_last_cron():
    """불완전 데이터 텔레그램 경고는 마지막 회차에서만 간다 → daily.yml의 마지막 cron과 같아야 한다."""
    import re
    from pathlib import Path
    yml = (Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml").read_text(encoding="utf-8")
    crons = re.findall(r'-\s*cron:\s*"([^"]+)"', yml)
    assert crons, "daily.yml에서 cron 줄을 못 찾음"
    assert daily.LAST_SCHEDULE == crons[-1]

# ---------- FTD(기록용) ----------
def test_ftd_state_machine():
    from minervini import ftd
    # 100 → 91(-9%, 조정) → 장중 새 저점 → 반등 1~3일 → 4일째 +2%·거래량 증가 = FTD
    rows = [  # (close, low, volume)
        (100, 99, 10), (95, 94, 10), (91, 90, 10),          # 2일째: 조정 시작, 저점 90
        (90.5, 89, 10),                                     # 새 장중 저점 89 → 0일
        (91, 90, 10), (91.5, 90.5, 9), (91.2, 90.8, 9),     # 1, 2, 3일째(하락일도 센다)
        (93.1, 91, 12),                                     # 4일째 +2.08%, 거래량 증가 → FTD
    ]
    idx = pd.bdate_range("2026-01-05", periods=len(rows))
    df = pd.DataFrame(rows, columns=["Close", "Low", "Volume"], index=idx)
    st = ftd.state(df)
    assert st["in_correction"] is False and st["last_ftd"] == str(idx[-1].date())
    # 같은 날 거래량이 줄면 FTD 아님
    df2 = df.copy(); df2.iloc[-1, 2] = 8
    st2 = ftd.state(df2)
    assert st2["in_correction"] is True and st2["rally_day"] == 4
