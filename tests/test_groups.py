import numpy as np
import pandas as pd

from minervini import groups
from minervini.indicators import Panel, compute


def _panel(n=300, seed=1):
    """S1(6종목): 마지막 5일 신고가 돌파 / S2(5종목): 횡보 / S3(2종목): 돌파하지만 종목 수 부족 / 나머지 20종목: 무작위."""
    rng = np.random.default_rng(seed)
    dates = [str(d.date()) for d in pd.bdate_range("2025-01-01", periods=n)]
    cols, close = [], []
    common = 0.01 * rng.standard_normal(n)
    for k in range(6):
        c = 100 * (1 + 0.002 * rng.standard_normal(n)) * np.exp(np.cumsum(common) * 0.2)
        c[-5:] = np.linspace(c[-6] * 1.06, c[-6] * 1.15, 5)
        cols.append(f"1{k:04d}0"); close.append(c)
    for k in range(5):
        cols.append(f"2{k:04d}0"); close.append(100 * (1 + 0.002 * rng.standard_normal(n)))
    for k in range(2):
        c = 100 * (1 + 0.002 * rng.standard_normal(n)); c[-3:] = c[-4] * 1.2
        cols.append(f"3{k:04d}0"); close.append(c)
    for k in range(20):
        cols.append(f"9{k:04d}0"); close.append(100 * np.exp(np.cumsum(0.01 * rng.standard_normal(n))))
    C = pd.DataFrame(np.array(close).T * 100, index=dates, columns=cols)   # 주가 1만 원 근처
    p = Panel(C * 0.998, C * 1.005, C * 0.99, C, pd.DataFrame(1e7, index=dates, columns=cols))
    sec = pd.Series({c: {"1": "S1", "2": "S2", "3": "S3"}.get(c[0], "S9") for c in cols})
    sec = sec.drop([c for c in cols if c.startswith("9")][:10])        # 10종목은 업종 정보 없음
    return p, sec


def test_gate_cycle_start():
    assert groups.gate_cycle_start(pd.Series([False, True, True, False, True, True])) == 4
    assert groups.gate_cycle_start(pd.Series([True, True])) == 0
    assert groups.gate_cycle_start(pd.Series([False, False])) is None


def test_sector_board_rank_frac_and_order():
    p, sec = _panel()
    f = compute(p)
    n = len(p.dates)
    f.gate_open = pd.Series([i >= n - 10 for i in range(n)], index=p.dates)   # 10일 전 게이트 열림
    b = groups.sector_board(p, f, sec).set_index("sector")
    assert b.loc["S1", "nh10"] == 6 and b.loc["S1", "members"] == 6 and b.loc["S1", "frac"] == 1.0
    assert b.loc["S1", "rank"] == 1
    assert np.isnan(b.loc["S3", "rank"])                 # 유동성 종목 5개 미만이면 순위 없음
    assert np.isnan(b.loc["S2", "rank"])                 # 신고가 없으면 순위 없음
    assert b.loc["S1", "order"] == 1                     # 게이트 열린 뒤 가장 먼저 신고가 2건
    assert b.loc["S1", "rel20"] > 0
    assert groups.UNCLASSIFIED in b.index and np.isnan(b.loc[groups.UNCLASSIFIED, "rank"])


def test_sector_board_without_sector_data():
    p, _ = _panel()
    f = compute(p)
    b = groups.sector_board(p, f, None)
    assert len(b) == 0
    t = groups.tag_codes(p, f, None, b, ["100000"])["100000"]
    assert t["sector"] is None and t["sector_rank"] is None and t["peer_nh10"] is not None


def test_peer_counts_and_tags():
    p, sec = _panel()
    f = compute(p)
    board = groups.sector_board(p, f, sec)
    tags = groups.tag_codes(p, f, sec, board, ["100000", "900000", "없는코드"])
    assert set(tags) == {"100000", "900000"}
    t = tags["100000"]
    assert t["sector"] == "S1" and t["sector_rank"] == 1 and t["sector_frac"] == 1.0
    assert t["peer_nh10"] is not None and 0 <= t["peer_nh10"] <= groups.PEER_K
    assert t["crowded"] is True                          # 업종 100% 신고가 → 과열
    assert tags["900000"]["sector_rank"] is None


def test_append_csv_replaces_same_date(tmp_path):
    f = tmp_path / "g" / "x.csv"
    groups.append_csv(f, [{"date": "2026-12-01", "v": 1}], ["date", "v"], "2026-12-01")
    groups.append_csv(f, [{"date": "2026-12-02", "v": 2}, {"date": "2026-12-02", "v": None}], ["date", "v"], "2026-12-02")
    groups.append_csv(f, [{"date": "2026-12-02", "v": 3}], ["date", "v"], "2026-12-02")
    df = pd.read_csv(f, dtype=str)
    assert df.values.tolist() == [["2026-12-01", "1"], ["2026-12-02", "3"]]


def test_short_sector():
    from minervini.report import short_sector
    assert short_sector("소프트웨어 개발 및 공급업") == "소프트웨어 개발"
    assert short_sector("기타 화학제품 제조업") == "기타 화학제품"
    assert short_sector("그외 기타 전문, 과학 및 기술 서비스업").endswith("…")
