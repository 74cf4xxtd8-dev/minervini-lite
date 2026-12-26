"""H-02 ③ 지표 계산에 미래 값이 섞이는지 보는 시험(합성 일봉, 읽기 전용).

방법: 전체 기간으로 계산한 값과, 어느 날 t에서 자른 자료로 계산한 값이 t까지 모두 같아야 한다. 다르면 t 뒤의 값을 썼다는 뜻이다.
돌리기: 저장소 맨 위에서 PYTHONPATH=. python research/h02_lookahead/lookahead.py
"""
from __future__ import annotations

import sys

import numpy as np
import pandas as pd

from minervini import config as K
from minervini import indicators, portfolio, trades
from minervini.indicators import Panel

DAYS, CODES, START = 620, 160, 330
CUTS = range(START + 5, DAYS, 23)
LAST = CUTS[-1]          # 이 날 앞까지만 비교에 들어간다


def panel(seed: int) -> Panel:
    """추세·돌파가 나오게 만든 무작위 일봉. 거래정지(거래량 0, 시가·고가·저가 0), 늦은 상장, 상장폐지, 빈 날을 섞는다."""
    r = np.random.default_rng(seed)
    market = r.normal(0.0008, 0.006, DAYS) + 0.004 * np.sin(np.arange(DAYS) / 45)
    drift = r.normal(0.0005, 0.0012, CODES)
    ret = market[:, None] + drift + r.normal(0, 0.02, (DAYS, CODES)) + (r.random((DAYS, CODES)) < 0.02) * r.normal(0.08, 0.04, (DAYS, CODES))
    c = 5000 * np.exp(np.cumsum(ret, axis=0))
    o = c * np.exp(-ret * r.random((DAYS, CODES)) * 0.9)
    h = np.maximum(o, c) * (1 + np.abs(r.normal(0, 0.008, (DAYS, CODES))))
    lo = np.minimum(o, c) * (1 - np.abs(r.normal(0, 0.008, (DAYS, CODES))))
    v = r.lognormal(12.5, 0.4, (DAYS, CODES)) * (1 + 25 * np.abs(ret))
    halt = r.random((DAYS, CODES)) < 0.003
    for a in (o, h, lo, v):
        a[halt] = 0
    c[halt] = np.vstack([c[:1], c[:-1]])[halt]
    for j in range(CODES):
        if j % 10 == 0:
            for a in (o, h, lo, c, v):
                a[: r.integers(50, 350), j] = np.nan          # 늦은 상장
        elif j % 10 == 1:
            for a in (o, h, lo, c, v):
                a[r.integers(400, 600):, j] = np.nan           # 상장폐지
    idx, cols = pd.bdate_range("2024-01-01", periods=DAYS), [f"{j:06d}" for j in range(CODES)]
    return Panel(*(pd.DataFrame(a, index=idx, columns=cols) for a in (o, h, lo, c, v)))


def cut(p: Panel, n: int) -> Panel:
    return Panel(p.open.iloc[:n], p.high.iloc[:n], p.low.iloc[:n], p.close.iloc[:n], p.volume.iloc[:n])


def everything(p: Panel, compute=indicators.compute) -> dict:
    f = compute(p)
    a = trades.arrays(p, f)
    out = {"features": f}
    for acc, c in (("A", trades.candidates_a(p, f, a, START)), ("C", trades.candidates_c(p, f, a))):
        res = portfolio.replay(c, START)
        nav = portfolio.nav_series(res, f.close.values, {x: i for i, x in enumerate(p.codes)}, START, a.n)
        out[acc] = (c, res, nav)
    return out


def differences(full: dict, part: dict, n: int) -> list[str]:
    """n일까지 자른 계산(part)이 전체 계산(full)의 앞 n일과 다른 항목."""
    bad = []
    for name, x in vars(part["features"]).items():
        y = getattr(full["features"], name).iloc[:n]
        same = np.array_equal(x.values, y.values) if x.values.dtype == bool else np.allclose(x.values.astype(float), y.values.astype(float), rtol=1e-9, atol=1e-9, equal_nan=True)
        if not same:
            bad.append(name)
    last = n - 1
    for acc in "AC":
        def known(cands):      # last일 저녁에 알 수 있는 거래 내용
            return sorted((t.code, t.signal_idx, t.entry_idx, round(t.entry_px, 6), t.gate,
                           (t.exit_idx, round(t.exit_px, 6), t.reason) if t.status == "closed" and t.exit_idx <= last else None,
                           (t.half_idx, round(t.r1, 9)) if t.half_idx is not None and t.half_idx <= last else None)
                          for t in cands if t.entry_idx <= last)
        if known(full[acc][0]) != known(part[acc][0]):
            bad.append(f"{acc} 후보 거래")
        took = lambda r: [(p.trade.code, p.trade.entry_idx, round(p.amount, 3)) for p in r.positions if p.trade.entry_idx <= last]
        if took(full[acc][1]) != took(part[acc][1]):
            bad.append(f"{acc} 진입·금액")
        nav = lambda rows: np.array([r["nav"] for r in rows if r["idx"] <= last])
        if not np.allclose(nav(full[acc][2]), nav(part[acc][2]), rtol=1e-9):
            bad.append(f"{acc} 평가액")
    return bad


def leaky(kind: str):
    """일부러 미래 값을 섞은 계산. 시험이 이런 잘못을 잡는지 확인하는 데만 쓴다."""
    def compute(p: Panel):
        f = indicators.compute(p)
        if kind == "내일 피봇":
            f.pivot = f.pivot.shift(-1).fillna(f.pivot)
        elif kind == "내일 게이트":
            f.gate_open = f.gate_open.shift(-1, fill_value=False)
        elif kind == "전체 기간 순위":
            f.rs = f.rs - f.rs.mean() + 50
        return f
    return compute


def split(factor: float = 5, day: int = 560):
    """액면분할이 과거 계산을 바꾸는지: 수정주가는 분할 전 가격을 나누지만 네이버 거래량은 그대로라, 옛 거래대금이 작아진다."""
    before = after = common = low_price = 0
    for seed in range(4):
        p = panel(seed)
        q = Panel(*(x.copy() for x in (p.open, p.high, p.low, p.close, p.volume)))
        for x in (q.open, q.high, q.low, q.close):
            x.iloc[:day] /= factor
        a, b = (indicators.compute(x).first_a.iloc[START:day].values for x in (p, q))
        before, after, common = before + a.sum(), after + b.sum(), common + (a & b).sum()
        low_price += (a & (q.close.iloc[START:day].values < K.MIN_PRICE)).sum()
    print(f"모든 종목이 나중에 {factor:g}대 1로 분할된 것으로 바꾸면, 분할 전 기간의 A 신호 {before}건 중 {common}건만 남음"
          f"(사라진 것 중 주가 {K.MIN_PRICE}원 미만 {low_price}건, 새로 생긴 것 {after - common}건)")


def main() -> int:
    failed = 0
    totals = {k: 0 for k in ("cuts", "A", "C", "A_taken", "C_taken", "gate_open", "gate_closed")}
    for seed in range(4):
        p = panel(seed)
        full = everything(p)
        g = full["features"].gate_open.iloc[START:LAST]
        totals["gate_open"] += int(g.sum()); totals["gate_closed"] += int((~g).sum())
        for acc in "AC":
            totals[acc] += sum(START <= t.entry_idx < LAST for t in full[acc][0]); totals[acc + "_taken"] += sum(x.trade.entry_idx < LAST for x in full[acc][1].positions)
        for n in CUTS:
            totals["cuts"] += 1
            bad = differences(full, everything(cut(p, n)), n)
            if bad:
                failed += 1
                print(f"다름: 자료 {seed}, {n}일에서 자름: {bad}")
    print("자른 곳", totals["cuts"], "· 다른 곳", failed, "·", totals)
    split()
    p = panel(0)
    for kind in ("내일 피봇", "내일 게이트", "전체 기간 순위"):
        c = leaky(kind)
        full = everything(p, c)
        hit = [n for n in CUTS if differences(full, everything(cut(p, n), c), n)]
        print(f"일부러 섞은 잘못 '{kind}': {len(hit)}/{len(CUTS)}곳에서 잡음")
        failed += not hit
    return failed


if __name__ == "__main__":
    sys.exit(main() > 0)
