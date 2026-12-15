"""H-01 비용 민감도 시험 (가설 장부 docs/strategy/hypotheses.md, 이슈 #9-1·#11).

운영 코드(minervini/)와 config.py는 바꾸지 않는다. 이 스크립트 안에서만 비용 값을 바꿔 같은 백테스트를 다시 돌린다.
거래 경로(진입·청산 시점)는 비용과 무관하므로 후보 거래는 한 번만 만들고, 비용은 포트폴리오 재생(크기 규칙의
승률·손익 판단 포함)과 성과 계산에만 들어간다.

시나리오
- 고정 왕복 비용: 0.25%(현행) / 0.35% / 0.50% (#9-1 제안)
- 연도별 실제 세율: 청산일이 속한 해의 매도 거래세 + 수수료 0.03%(편도 0.015%×2) + 슬리피지 0.00 / 0.10 / 0.20 / 0.30%
  (#11 슬리피지 민감도와 같이 처리)

데이터: 현재 상장 보통주 일봉(네이버, FinanceDataReader). 상장폐지 종목이 없으므로 생존편향이 남는다(검증 원칙 1 → "참고" 결과).

사용(GitHub Actions에서): python -m research.h01_cost --out research/h01
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from minervini import collect, config as K
from minervini.daily import build_panel
from minervini.indicators import compute
from minervini.portfolio import max_drawdown, nav_series, replay
from minervini.trades import Trade, arrays, candidates_a, candidates_c
from minervini.universe import common_stocks

FETCH_START = "2015-01-01"    # 지표 준비 기간(250일) 포함
BT_START = "2016-01-01"       # 백테스트 시작(C3 재현 확인과 같은 출발 연도)
COMMISSION = 0.0003           # 왕복 수수료(온라인 편도 0.015% 가정)

# 매도 거래세(코스피는 거래세+농특세 합계, 코스닥은 거래세). 두 시장이 같은 해만 있어 시장 구분 없이 쓴다.
# 2019-05-30 인하는 해 단위로 근사(2019년 전체 0.25%).
SELL_TAX = {2015: 0.0030, 2016: 0.0030, 2017: 0.0030, 2018: 0.0030, 2019: 0.0025, 2020: 0.0025,
            2021: 0.0023, 2022: 0.0023, 2023: 0.0020, 2024: 0.0018, 2025: 0.0015, 2026: 0.0020, 2027: 0.0020}

FLAT = [0.0025, 0.0035, 0.0050]
SLIPS = [0.0, 0.0010, 0.0020, 0.0030]

_ORIG_RET = Trade.ret
_ORIG_MARK = Trade.mark


def set_flat(cost: float):
    K.COST = cost
    Trade.ret = _ORIG_RET
    Trade.mark = _ORIG_MARK


def set_yearly(years: np.ndarray, slip: float):
    """청산일(보유 중이면 평가일) 해의 세율 + 수수료 + 슬리피지."""

    def cost_at(idx: int) -> float:
        return SELL_TAX[int(years[idx])] + COMMISSION + slip

    def ret(self):
        g = self.gross
        return None if g is None else g - cost_at(self.exit_idx)

    def mark(self, close_px, day_idx):
        r2 = close_px / self.entry_px - 1
        c = cost_at(day_idx)
        if self.half_idx is not None and self.half_idx <= day_idx:
            return 0.5 * self.r1 + 0.5 * r2 - c
        return r2 - c

    Trade.ret = property(ret)
    Trade.mark = mark


def metrics(cands, close, code_ix, start_idx, n, dates, base_positions=None) -> dict:
    res = replay(cands, start_idx)
    rows = nav_series(res, close, code_ix, start_idx, n)
    navs = np.array([r["nav"] for r in rows])
    years = (n - start_idx) / 252
    cagr = (navs[-1] / K.CAPITAL) ** (1 / years) - 1
    mdd = max_drawdown(list(navs))
    closed = [t for t in cands if t.entry_idx >= start_idx and t.status == "closed"]
    rets = np.array([t.ret for t in closed])
    taken = [p for p in res.positions if p.trade.status == "closed"]
    prets = np.array([p.trade.ret for p in taken])
    # 구간별 CAGR(연도별 nav)
    by_year = {}
    yr = np.array([int(dates[r["idx"]][:4]) for r in rows])
    for y in sorted(set(yr)):
        m = np.where(yr == y)[0]
        prev = navs[m[0] - 1] if m[0] > 0 else K.CAPITAL
        by_year[str(y)] = float(navs[m[-1]] / prev - 1)
    return {
        "cagr": float(cagr), "mdd": float(mdd), "calmar": float(cagr / abs(mdd)) if mdd < 0 else None,
        "final_mult": float(navs[-1] / K.CAPITAL),
        "entries": len(res.positions), "closed_taken": len(taken),
        "taken_win": float(np.mean(prets > 0)) if len(prets) else None,
        "taken_mean": float(np.mean(prets)) if len(prets) else None,
        "cand_trades": len(closed), "cand_win": float(np.mean(rets > 0)), "cand_mean": float(np.mean(rets)),
        "big_size_share": float(np.mean([p.size == K.SIZE_BIG for p in res.positions])) if res.positions else None,
        "by_year": by_year,
        # 경로 고정 비교: 기준(0.25%) 시나리오의 진입·금액을 그대로 두고 비용만 바꾼 실현손익(기준금액 대비)
        "same_entries_pnl": (float(sum(p.amount * p.trade.ret for p in base_positions if p.trade.status == "closed")
                                   / K.CAPITAL) if base_positions is not None else None),
        "_positions": res.positions,
    }


def analyze(p, out: Path, meta: dict):
    f = compute(p)
    a = arrays(p, f)
    dates = list(p.dates)
    n = len(dates)
    start_idx = next(i for i, d in enumerate(dates) if d >= BT_START)
    t0 = time.time()
    cands = {"A": candidates_a(p, f, a, start_idx), "C": candidates_c(p, f, a)}
    meta["cand_seconds"] = round(time.time() - t0, 1)
    code_ix = {c: k for k, c in enumerate(p.codes)}
    years = np.array([int(d[:4]) for d in dates])
    close = f.close.values

    # 거래 경로가 비용과 무관한지 확인(같은 후보 목록을 모든 시나리오에 쓴다)
    scen = []
    for c in FLAT:
        scen.append((f"flat_{c * 100:.2f}", "flat", c, None))
    for s in SLIPS:
        scen.append((f"yearly_slip_{s * 100:.2f}", "yearly", None, s))

    results = {}
    base = None
    for name, kind, c, s in scen:
        if kind == "flat":
            set_flat(c)
        else:
            set_yearly(years, s)
        if base is None:
            set_flat(0.0025)
            base = {acc: replay(cl, start_idx).positions for acc, cl in cands.items()}
            set_flat(c) if kind == "flat" else set_yearly(years, s)
        results[name] = {acc: metrics(cl, close, code_ix, start_idx, n, dates, base[acc]) for acc, cl in cands.items()}
        for v in results[name].values():
            v.pop("_positions")
        print(name, {acc: (round(v["cagr"] * 100, 2), round(v["mdd"] * 100, 1)) for acc, v in results[name].items()},
              flush=True)
    set_flat(0.0025)

    # 거래 비용 평균(연도별 시나리오에서 실제로 적용된 평균 왕복 비용)
    exit_years = [int(years[t.exit_idx]) for cl in cands.values() for t in cl
                  if t.status == "closed" and t.entry_idx >= start_idx]
    meta["avg_yearly_tax"] = float(np.mean([SELL_TAX[y] for y in exit_years]))
    meta.update({"first_date": dates[0], "bt_start": dates[start_idx], "last_date": dates[-1],
                 "n_days_bt": n - start_idx, "n_codes": len(p.codes)})
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": results}, ensure_ascii=False, indent=1))
    (out / "results.md").write_text(render(meta, results))


def render(meta, results) -> str:
    L = ["# H-01 비용 민감도 — 실행 결과(자동 생성)", "",
         f"- 데이터: {meta['first_date']} ~ {meta['last_date']}, 종목 {meta['n_codes']}개(현재 상장 보통주, 생존편향 있음 → 참고)",
         f"- 백테스트 구간: {meta['bt_start']} ~ {meta['last_date']} ({meta['n_days_bt']}거래일)",
         f"- 수집 실패: {meta.get('failed', 0)}종목, 수집 {meta.get('fetch_seconds', 0)}초",
         f"- 연도별 시나리오의 평균 매도세(청산 거래 기준): {meta['avg_yearly_tax'] * 100:.3f}%", ""]
    for acc in ["A", "C"]:
        L += [f"## {acc} 계좌", "",
              "| 시나리오 | CAGR | MDD | Calmar | 최종 배수 | 진입 | 진입 거래 승률 | 진입 거래 평균 | 후보 거래 수 | 후보 승률 | 후보 평균 | 10% 크기 비중 | 경로 고정 실현손익 |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for name, r in results.items():
            v = r[acc]
            cal = f"{v['calmar']:.2f}" if v["calmar"] is not None else "-"
            L.append(f"| {name} | {v['cagr'] * 100:.1f}% | {v['mdd'] * 100:.1f}% | {cal} | {v['final_mult']:.2f} | "
                     f"{v['entries']} | {v['taken_win'] * 100:.1f}% | {v['taken_mean'] * 100:+.2f}% | {v['cand_trades']} | "
                     f"{v['cand_win'] * 100:.1f}% | {v['cand_mean'] * 100:+.2f}% | {v['big_size_share'] * 100:.0f}% | "
                     f"{v['same_entries_pnl'] * 100:+.1f}% |")
        L += ["", "연도별 수익률:", "", "| 시나리오 | " + " | ".join(results[next(iter(results))][acc]["by_year"]) + " |",
              "|---|" + "---|" * len(results[next(iter(results))][acc]["by_year"])]
        for name, r in results.items():
            L.append(f"| {name} | " + " | ".join(f"{x * 100:+.1f}%" for x in r[acc]["by_year"].values()) + " |")
        L.append("")
    return "\n".join(L)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/h01")
    ap.add_argument("--prices", default="", help="저장해 둔 긴 표(csv.gz)가 있으면 수집 대신 사용")
    ap.add_argument("--save-prices", default="")
    args = ap.parse_args(argv)
    meta = {"run_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if args.prices:
        long = pd.read_csv(args.prices, dtype={"code": str})
    else:
        lst = collect.listing()
        codes = common_stocks(lst)["Code"].tolist()
        r = collect.fetch_many(codes, FETCH_START)
        meta.update({"listed": len(codes), "failed": len(r.failed), "fetch_seconds": round(r.seconds)})
        print(f"fetched {len(r.frames)}/{len(codes)} in {r.seconds:.0f}s", flush=True)
        long = collect.to_long(r.frames)
        if args.save_prices:
            long.to_csv(args.save_prices, index=False, compression="gzip")
    p = build_panel(long)
    analyze(p, Path(args.out), meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
