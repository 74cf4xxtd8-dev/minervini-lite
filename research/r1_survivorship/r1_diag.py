"""R1 사후 진단(사전 등록 밖, 결과를 본 뒤 추가). 본 결과(results.json)는 바꾸지 않는다.

1. 포트폴리오 MDD 구간(고점·저점 날짜)과 연도별 수익률: M0/M1, A/C
2. 시장 게이트 열림 비율과 U0·U1 게이트가 다른 날 수
3. MDD 구간 안 손익을 상장폐지 종목 / 현재 상장 종목으로 나눔
4. 엔진 그대로(E0) 거래 중 거래정지일(거래량 0)에 청산된 거래 수와, 같은 거래가 처리 규칙(M0)에서 어떻게 끝났는지
5. 목록 누락 50건 스트레스(빠진 종목 거래가 모두 손절 −8.45%라고 가정)

사용: python research/r1_survivorship/r1_diag.py --cache r1cache --out research/r1_survivorship
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r1  # noqa: E402
from r1 import K, nav_series, replay  # noqa: E402


def dd_window(navs, dates):
    peak_i, peak, mdd, best = 0, -np.inf, 0.0, (0, 0)
    for i, v in enumerate(navs):
        if v > peak:
            peak, peak_i = v, i
        d = v / peak - 1
        if d < mdd:
            mdd, best = d, (peak_i, i)
    return mdd, dates[best[0]], dates[best[1]], best


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="r1cache")
    ap.add_argument("--out", default="research/r1_survivorship")
    args = ap.parse_args(argv)
    meta = {}
    long, listed, dl = r1.load_data(Path(args.cache), meta)
    U0, D = set(listed["Code"]), set(dl["Code"])
    K.COST = 0.0045
    out, notes = {}, []
    gates = {}
    for u, codes in [("0", U0), ("1", U0 | D)]:
        c = r1.make_ctx(r1.panel_of(long, codes), D)
        dates = list(c.p.dates)
        s = next(i for i, d in enumerate(dates) if d >= r1.BT_START)
        gates[u] = c.f.gate_open.iloc[s:]
        mc = r1.run_rules(c, s, 60, True)
        code_ix = {x: k for k, x in enumerate(c.p.codes)}
        o = {"gate_open_share": float(c.f.gate_open.iloc[s:].mean())}
        for acc, cl in mc.items():
            res = replay(cl, s)
            rows = nav_series(res, c.f.close.values, code_ix, s, c.n)
            navs = [r["nav"] for r in rows]
            dts = [dates[r["idx"]] for r in rows]
            mdd, pk, tr, (pi, ti) = dd_window(navs, dts)
            yr = pd.Series(navs, index=pd.to_datetime(dts))
            yearly = (yr.groupby(yr.index.year).last() / yr.groupby(yr.index.year).last().shift(1).fillna(K.CAPITAL) - 1)
            # MDD 구간 안에서 청산된 포지션 손익: 상장폐지 종목 / 그 밖
            lo, hi = rows[pi]["idx"], rows[ti]["idx"]
            inwin = [p for p in res.positions if p.trade.status == "closed" and lo < p.trade.exit_idx <= hi]
            pnl_d = sum(p.amount * p.trade.ret for p in inwin if p.trade.code in D) / K.CAPITAL
            pnl_l = sum(p.amount * p.trade.ret for p in inwin if p.trade.code not in D) / K.CAPITAL
            worst = sorted(inwin, key=lambda p: p.amount * p.trade.ret)[:5]
            o[acc] = {"mdd": mdd, "peak": pk, "trough": tr, "yearly": {str(k): float(v) for k, v in yearly.items()},
                      "in_dd_closed": len(inwin), "in_dd_pnl_delisted": pnl_d, "in_dd_pnl_listed": pnl_l,
                      "in_dd_worst5": [[p.trade.code, p.trade.code in D, dates[p.trade.entry_idx], dates[p.trade.exit_idx],
                                        p.trade.reason, round(float(p.trade.ret), 4), round(float(p.amount * p.trade.ret / K.CAPITAL), 4)]
                                       for p in worst],
                      "big_share": float(np.mean([p.size == K.SIZE_BIG for p in res.positions]))}
            notes.append(f"::notice title=dd-U{u}-{acc}::mdd {mdd * 100:.1f} {pk}->{tr} closed {len(inwin)} "
                         f"pnlD {pnl_d * 100:+.1f} pnlL {pnl_l * 100:+.1f} yearly "
                         + " ".join(f"{k[2:]}:{v * 100:+.1f}" for k, v in o[acc]["yearly"].items())
                         + f" worst {o[acc]['in_dd_worst5'][:3]}")
        if u == "0":
            # 엔진 그대로 거래 중 거래정지일 청산
            eng = r1.run_engine(c, s)
            V = c.p.volume.values
            st = {}
            for acc in ["A", "C"]:
                key = {(t.code, t.entry_idx): t for t in mc[acc]}
                hit = [t for t in eng[acc] if t.status == "closed" and t.entry_idx >= s and not (V[t.exit_idx, code_ix[t.code]] > 0)]
                pair = [(t, key.get((t.code, t.entry_idx))) for t in hit]
                pair = [(a, b) for a, b in pair if b is not None and b.status == "closed"]
                st[acc] = {"engine_exits_on_suspended_day": len(hit),
                           "engine_mean": float(np.mean([t.ret for t in hit])) if hit else None,
                           "rules_mean_same_trades": float(np.mean([b.ret for _, b in pair])) if pair else None,
                           "paired": len(pair),
                           "engine_reasons": pd.Series([t.reason for t in hit]).value_counts().to_dict(),
                           "rules_reasons": pd.Series([b.reason for _, b in pair]).value_counts().to_dict()}
                pair.sort(key=lambda x: -x[1].ret)
                st[acc]["top10"] = [[a.code, dates[a.entry_idx], dates[a.exit_idx], a.reason, round(float(a.ret), 3),
                                     dates[b.exit_idx], b.reason, round(float(b.ret), 3),
                                     int((~(V[a.exit_idx:b.exit_idx + 1, code_ix[a.code]] > 0)).sum())]
                                    for a, b in pair[:10]]
                st[acc]["rules_median_same_trades"] = float(np.median([b.ret for _, b in pair])) if pair else None
                rest = [t.ret for t in mc[acc] if t.status == "closed" and t.entry_idx >= s
                        and (t.code, t.entry_idx) not in {(a.code, a.entry_idx) for a, _ in pair}]
                st[acc]["M0_mean_without_paired"] = float(np.mean(rest))
                notes.append(f"::notice title=susp-{acc}::{json.dumps(st[acc], ensure_ascii=False)[:3000]}")
            o["suspended_exit_effect"] = st
        out[f"U{u}"] = o
        del c, mc
    g0, g1 = gates["0"], gates["1"]
    j = g0.index.intersection(g1.index)
    out["gate_diff_days"] = int((g0.loc[j] != g1.loc[j]).sum())
    out["gate_days"] = int(len(j))
    res = json.loads((Path(args.out) / "results.json").read_text())["results"]
    stress = {}
    for acc in ["A", "C"]:
        t = res["M1"][acc]["full"]["trades"]
        extra = res["delist"][acc]["missing50"]["extra_trades"]
        stress[acc] = (t["mean"] * t["n"] + extra * (-0.08 - K.COST)) / (t["n"] + extra)
    out["missing50_all_stop"] = stress
    notes.append(f"::notice title=gate::share U0 {out['U0']['gate_open_share']:.3f} U1 {out['U1']['gate_open_share']:.3f} "
                 f"diff {out['gate_diff_days']}/{out['gate_days']} miss50_all_stop {json.dumps(stress)}")
    Path(args.out, "diag.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    Path("notices.txt").write_text("\n".join(notes) + "\n")
    print("\n".join(notes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
