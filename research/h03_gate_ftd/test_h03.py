"""H-03 연구 코드의 합성 데이터 시험(연구 폴더 안에서만 돈다). python -m pytest research/h03_gate_ftd -q"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h03  # noqa: E402
from h03 import FTD  # noqa: E402


def _idx(n=900, seed=1):
    rng = np.random.default_rng(seed)
    r = rng.normal(0, 0.015, n)
    r[200:230] = -0.01
    r[500:520] = -0.012
    c = 1000 * np.exp(np.cumsum(r))
    d = pd.DataFrame({"Open": c, "High": c * 1.005, "Low": c * (1 - np.abs(rng.normal(0, 0.01, n))), "Close": c,
                      "Volume": rng.integers(1000, 2000, n).astype(float)},
                     index=[str(x.date()) for x in pd.bdate_range("2014-01-01", periods=n)])
    return d


def test_ftd_series_matches_engine_state():
    for seed in [1, 2, 3]:
        d = _idx(seed=seed)
        s = h03.ftd_series(d)
        assert (~s).sum() > 0
        for k in range(50, len(d), 7):
            assert FTD.state(d.iloc[: k + 1])["in_correction"] == (not s.iloc[k])


def test_ftd_series_params_match_patched_engine():
    d = _idx(seed=4)
    s = h03.ftd_series(d, dd=0.06, min_day=3)
    FTD.DRAWDOWN, FTD.MIN_DAY = 0.06, 3
    try:
        for k in range(50, len(d), 11):
            assert FTD.state(d.iloc[: k + 1])["in_correction"] == (not s.iloc[k])
    finally:
        FTD.DRAWDOWN, FTD.MIN_DAY = 0.08, 4


def test_hysteresis_and_consec():
    nh = np.array([12, 12, 6, 4, 12, 12.0])
    br = np.array([.5, .5, .5, .5, .3, .5])
    assert h03.hysteresis(nh, br).tolist() == [True, True, True, False, False, True]
    assert h03.consec2(np.array([1, 1, 0, 1, 1], bool)).tolist() == [False, True, False, False, True]


def test_align_ffill():
    s = pd.Series([True, False], index=["2020-01-02", "2020-01-06"])
    assert h03.align(s, ["2020-01-01", "2020-01-03", "2020-01-06", "2020-01-07"]).tolist() == [True, True, False, False]


def test_parse_page(tmp_path):
    p = tmp_path / "p.html"
    p.write_text("<h2>시장 게이트 최근 20거래일</h2><div class=\"tw\"><table><thead><tr><th>날짜</th></tr></thead><tbody>"
                 "<tr><td>2026-12-18</td><td>3.8%</td><td>70.4%</td><td>닫힘</td></tr>"
                 "<tr><td>2026-11-30</td><td>10.6%</td><td>65.3%</td><td>열림</td></tr></tbody></table></div>" + " " * 100,
                 encoding="utf-8")
    r = h03.parse_page(str(p))
    assert [(x["date"], x["nh_pct"], round(x["breadth"], 4), x["open"]) for x in r] == \
        [("2026-12-18", 3.8, 0.704, False), ("2026-11-30", 10.6, 0.653, True)]
