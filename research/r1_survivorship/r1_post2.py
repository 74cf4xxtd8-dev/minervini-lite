"""R1 사후 2차(독립 검토 '수정 후 통과' 반영, 사전 등록 밖). 본 결과(results.json)는 바꾸지 않는다.

1. 2×2 분해: (U0 후보 + U0 게이트 = M0), (U1 후보 + U0 게이트), (U0 후보 + U1 게이트), (U1 후보 + U1 게이트 = M1)
   후보 = 유니버스별 compute()의 신호·RS·청산 경로(처리 규칙 1~6, N=60). 게이트 = 다른 유니버스의 gate_open을 날짜로 맞춰 바꿔 끼움.
2. 각 칸의 MDD 구간(고점→저점) 손익을 평가손익 포함(mark-to-market)으로 상장폐지 종목 / 현재 상장 종목으로 나눔
3. 사후 재분류 민감도: 파산 아닌 '해산' 사유와 '완전자회사' 편입을 합병·주식교환으로 보고 X1·G1·2-3·2-5 표를 다시 냄
4. 'delist'·'time_halted' 청산 거래의 마지막 거래일 ~ 폐지일 간격과 그 사이 정지 행 수
5. 운영 출처(FinanceDataReader, collect.stock_daily) 거래정지일 O/H/L 확인(읽기 전용) + 모의 계좌 청산일이 거래정지일인지(코드·청산일만 읽음)

사용: python research/r1_survivorship/r1_post2.py --cache r1cache --out research/r1_survivorship [--ledger-dir /tmp/ledger]
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r1  # noqa: E402
from r1 import K, nav_series, replay  # noqa: E402

PERIODS = {"full": (r1.BT_START, "2099-12-31"), "2016_2021": r1.SUB1, "2022_end": r1.SUB2}
NOTES: list[str] = []


def note(title, msg):
    NOTES.append(f"::notice title={title}::{msg}"[:3900])


def reclass(reason: str, cat: str) -> str:
    s = str(reason)
    if "완전자회사" in s:
        return r1.MERGER
    if "해산" in s and not re.search(r"파산|부도|회생", s):
        return r1.MERGER
    return cat


def with_gate(cands: dict, dates: list, gate_other: pd.Series) -> tuple[dict, int]:
    """A: 진입일 전날 게이트, C: 셋업일(signal_idx) 게이트를 다른 유니버스 값으로 바꾼 사본."""
    g = gate_other.astype(bool)
    gprev = g.shift(1, fill_value=False)
    miss = 0
    out = {}
    for acc, cl in cands.items():
        new = []
        for t in cl:
            t2 = copy.copy(t)
            if acc == "A":
                d = dates[t.entry_idx]
                v = gprev.get(d)
            else:
                d = dates[t.signal_idx]
                v = g.get(d)
            if v is None:
                miss += 1
                v = False
            t2.gate = bool(v)
            new.append(t2)
        out[acc] = new
    return out, miss


def pnl_at(pos, d: int, closeF: np.ndarray, j: int) -> float:
    t = pos.trade
    if t.entry_idx > d:
        return 0.0
    if t.status == "closed" and t.exit_idx <= d:
        return pos.amount * t.ret
    px = closeF[d, j]
    if np.isnan(px):
        px = t.entry_px
    return pos.amount * t.mark(px, d)


def cell_eval(cands: dict, U: dict, D: set) -> dict:
    dates, close, code_ix, closeF = U["dates"], U["close"], U["code_ix"], U["closeF"]
    out = {}
    for acc, cl in cands.items():
        o = {}
        for pname, (lo, hi) in PERIODS.items():
            s, e = r1.idx_range(dates, lo, hi)
            closed = [t for t in cl if s <= t.entry_idx <= e and t.status == "closed"]
            pf = r1.portfolio(cl, close, code_ix, dates, s, e)
            res = pf.pop("_res")
            st = r1.trade_stats(closed)
            o[pname] = {"n": st["n"], "mean": st["mean"], "gate_n": st["gate_n"], "gate_mean": st["gate_mean"],
                        "cagr": pf["cagr"], "mdd": pf["mdd"], "entries": pf["entries"]}
            if pname != "full":
                continue
            # MDD 구간 평가손익 분해(mark-to-market)
            rows = nav_series(res, close, code_ix, s, e + 1)
            navs = [r["nav"] for r in rows]
            peak_i, peak, mdd, best = 0, -np.inf, 0.0, (0, 0)
            for i, v in enumerate(navs):
                if v > peak:
                    peak, peak_i = v, i
                if v / peak - 1 < mdd:
                    mdd, best = v / peak - 1, (peak_i, i)
            dp, dt_ = rows[best[0]]["idx"], rows[best[1]]["idx"]
            contrib = []
            for pos in res.positions:
                j = code_ix[pos.trade.code]
                c = pnl_at(pos, dt_, closeF, j) - pnl_at(pos, dp, closeF, j)
                if c != 0:
                    contrib.append((pos.trade.code in D, c, pos))
            cd = sum(c for f, c, _ in contrib if f)
            cl_ = sum(c for f, c, _ in contrib if not f)
            nav_diff = navs[best[1]] - navs[best[0]]
            worst = sorted(contrib, key=lambda x: x[1])[:5]
            o["dd_mtm"] = {"mdd": mdd, "peak": dates[dp], "trough": dates[dt_], "peak_nav_pct": navs[best[0]] / K.CAPITAL,
                           "delisted_pct_capital": cd / K.CAPITAL, "listed_pct_capital": cl_ / K.CAPITAL,
                           "check_sum_minus_nav_diff": (cd + cl_ - nav_diff) / K.CAPITAL,
                           "positions_delisted": sum(1 for f, _, _ in contrib if f),
                           "positions_listed": sum(1 for f, _, _ in contrib if not f),
                           "worst5": [[p.trade.code, f, dates[p.trade.entry_idx],
                                       dates[p.trade.exit_idx] if p.trade.status == "closed" else None,
                                       p.trade.reason, round(c / K.CAPITAL, 4)] for f, c, p in worst]}
        out[acc] = o
    return out


def build(long, codes, D):
    c = r1.make_ctx(r1.panel_of(long, codes), D)
    dates = list(c.p.dates)
    s = next(i for i, d in enumerate(dates) if d >= r1.BT_START)
    mc = r1.run_rules(c, s, 60, True)
    close = c.f.close.values
    U = {"dates": dates, "s": s, "close": close, "closeF": pd.DataFrame(close).ffill().values,
         "code_ix": {x: k for k, x in enumerate(c.p.codes)}, "gate": pd.Series(c.f.gate_open.values, index=dates)}
    return c, mc, U


def gap_table(c, mc, U, dl: pd.DataFrame) -> list:
    """'delist'·'time_halted' 청산 거래: 마지막 거래일 ~ 폐지일 간격과 정지 행 수."""
    dates, s = U["dates"], U["s"]
    V = c.p.volume.values
    Cl = c.p.close.values
    info = dl.set_index("Code")
    rows = []
    for acc, cl in mc.items():
        for t in cl:
            if t.entry_idx < s or t.status != "closed" or t.reason not in ("delist", "time_halted"):
                continue
            j = U["code_ix"][t.code]
            lv = int(c.last_valid[j])
            after = slice(lv + 1, c.n)
            halted_after = int(((Cl[after, j] > 0) & ~(V[after, j] > 0)).sum())
            dd = info.loc[t.code, "DelistingDate"] if t.code in info.index else None
            rows.append({"account": acc, "code": t.code, "reason": t.reason,
                         "cat": info.loc[t.code, "cat"] if t.code in info.index else "",
                         "entry": dates[t.entry_idx], "exit": dates[t.exit_idx], "last_trade": dates[lv],
                         "delisting_date": str(pd.Timestamp(dd).date()) if dd is not None else None,
                         "gap_days": int((pd.Timestamp(dd) - pd.Timestamp(dates[lv])).days) if dd is not None else None,
                         "halted_rows_after_last_trade": halted_after,
                         "exit_to_last_trade_rows": lv - t.exit_idx,
                         "ret": round(float(t.ret), 4)})
    return rows


def fdr_check(long: pd.DataFrame, U0: set, ledger_dir: str | None) -> dict:
    """운영 경로(collect.stock_daily = FinanceDataReader)의 거래정지일 O/H/L. 읽기 전용."""
    from minervini import collect
    out = {}
    try:
        k = collect.stock_daily("035720", "2021-04-05", "2021-04-20")
        k = k.copy()
        k.index = [str(pd.Timestamp(x).date()) for x in k.index]
        out["kakao_035720_2021_04"] = [[d] + [float(v) for v in r] for d, r in zip(k.index, k.values)]
    except Exception as e:
        out["kakao_error"] = f"{type(e).__name__}: {e}"[:200]
    s = long[(long["volume"] == 0) & (long["close"] > 0) & (long["code"].isin(U0)) & (long["date"] >= "2023-01-01")]
    rng = np.random.default_rng(0)
    picks = []
    for kind, sub in [("sise_ohl0", s[s["low"] == 0]), ("sise_ohl_eq_close", s[(s["low"] == s["close"]) & (s["open"] == s["close"])])]:
        g = sub.drop_duplicates("code")
        if len(g):
            g = g.iloc[rng.choice(len(g), size=min(10 if kind == "sise_ohl0" else 5, len(g)), replace=False)]
        picks += [(kind, r.code, r.date) for r in g.itertuples()]
    res = []
    for kind, code, d in picks:
        try:
            lo = str((pd.Timestamp(d) - pd.Timedelta(days=5)).date())
            hi = str((pd.Timestamp(d) + pd.Timedelta(days=5)).date())
            f = collect.stock_daily(code, lo, hi)
            f.index = [str(pd.Timestamp(x).date()) for x in f.index]
            if d in f.index:
                r = f.loc[d]
                res.append({"kind": kind, "code": code, "date": d, "fdr_open": float(r["Open"]), "fdr_high": float(r["High"]),
                            "fdr_low": float(r["Low"]), "fdr_close": float(r["Close"]), "fdr_volume": float(r["Volume"])})
            else:
                res.append({"kind": kind, "code": code, "date": d, "fdr_missing_row": True})
        except Exception as e:
            res.append({"kind": kind, "code": code, "date": d, "error": f"{type(e).__name__}: {e}"[:120]})
    out["sample"] = res
    ok = [r for r in res if "fdr_low" in r and r["fdr_volume"] == 0]
    out["fdr_vol0_rows"] = len(ok)
    out["fdr_vol0_low0"] = sum(1 for r in ok if r["fdr_low"] == 0)
    out["fdr_vol0_ohl_eq_close"] = sum(1 for r in ok if r["fdr_low"] == r["fdr_close"] and r["fdr_open"] == r["fdr_close"])
    # 모의 계좌 청산일(코드·청산일만 읽음)이 거래정지일인지
    if ledger_dir:
        led = []
        for acc in ["A", "C"]:
            fp = Path(ledger_dir) / f"{acc}_trades.csv"
            if not fp.exists():
                continue
            t = pd.read_csv(fp, usecols=["code", "exit_date"], dtype={"code": str})
            t = t.dropna(subset=["exit_date"])
            for r in t.itertuples():
                code, d = str(r.code).zfill(6), str(r.exit_date)[:10]
                item = {"account": acc, "code": code, "exit_date": d}
                try:
                    f = collect.stock_daily(code, d, d)
                    if len(f):
                        x = f.iloc[0]
                        item.update({"fdr_volume": float(x["Volume"]), "fdr_low_is_0": bool(x["Low"] == 0)})
                    else:
                        item["fdr_missing_row"] = True
                except Exception as e:
                    item["error"] = f"{type(e).__name__}"
                led.append(item)
        out["ledger_exits"] = led
        out["ledger_exits_on_vol0"] = sum(1 for x in led if x.get("fdr_volume") == 0)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="r1cache")
    ap.add_argument("--out", default="research/r1_survivorship")
    ap.add_argument("--ledger-dir", default=None)
    args = ap.parse_args(argv)
    meta = {}
    long, listed, dl = r1.load_data(Path(args.cache), meta)
    dl["DelistingDate"] = pd.to_datetime(dl["DelistingDate"])
    U0, D = set(listed["Code"]), set(dl["Code"])
    K.COST = 0.0045
    OUT = {}

    # 5. 운영 출처 확인(먼저: 네트워크만, 가볍다)
    OUT["fdr_check"] = fdr_check(long, U0, args.ledger_dir)
    fc = OUT["fdr_check"]
    note("fdr", f"kakao {fc.get('kakao_035720_2021_04', fc.get('kakao_error'))}"[:1500])
    note("fdr-sample", f"vol0 rows {fc['fdr_vol0_rows']} low0 {fc['fdr_vol0_low0']} ohl=close {fc['fdr_vol0_ohl_eq_close']} "
                       f"ledger_on_vol0 {fc.get('ledger_exits_on_vol0')} ledger {fc.get('ledger_exits')}")

    # 3. 재분류
    dl2 = dl.copy()
    dl2["cat"] = [reclass(r, c) for r, c in zip(dl2["Reason"], dl2["cat"])]
    changed = dl2[dl2["cat"] != dl["cat"]]
    OUT["reclass"] = {"changed": len(changed), "by_old_cat": dl.loc[changed.index, "cat"].value_counts().to_dict(),
                      "reasons": changed["Reason"].astype(str).str.slice(0, 60).value_counts().to_dict(),
                      "by_cat_after": dl2["cat"].value_counts().to_dict()}
    merger1 = set(dl.loc[dl["cat"] == r1.MERGER, "Code"])
    merger2 = set(dl2.loc[dl2["cat"] == r1.MERGER, "Code"])

    c0, mc0, X0 = build(long, U0, D)
    OUT["gap_M0"] = gap_table(c0, mc0, X0, dl)
    del c0
    c1, mc1, X1 = build(long, U0 | D, D)
    OUT["gap_M1"] = gap_table(c1, mc1, X1, dl)
    OUT["jump_exits"] = {u: {acc: sum(1 for t in cl if t.reason == "jump" and t.entry_idx >= X["s"]) for acc, cl in mc.items()}
                         for u, mc, X in [("M0", mc0, X0), ("M1", mc1, X1)]}
    OUT["dates_equal"] = X0["dates"] == X1["dates"]

    # 1·2. 2×2 분해
    cells = {}
    cells["cand0_gate0"] = cell_eval(mc0, X0, D)
    m, miss = with_gate(mc0, X0["dates"], X1["gate"])
    cells["cand0_gate1"] = cell_eval(m, X0, D)
    OUT["gate_missing_c0g1"] = miss
    m, miss = with_gate(mc1, X1["dates"], X0["gate"])
    cells["cand1_gate0"] = cell_eval(m, X1, D)
    OUT["gate_missing_c1g0"] = miss
    cells["cand1_gate1"] = cell_eval(mc1, X1, D)
    OUT["cells"] = cells
    rj = Path(args.out, "results.json")
    if rj.exists():  # 대각선 칸 = 본 결과(M0·M1)인지 확인
        R = json.loads(rj.read_text())["results"]
        OUT["check_diag_vs_results"] = {
            f"{m}-{acc}-{p}": [round(cells[k][acc][p]["cagr"] - R[m][acc][p]["pf"]["cagr"], 10),
                               round((cells[k][acc][p]["gate_mean"] or 0) - (R[m][acc][p]["trades"]["gate_mean"] or 0), 10)]
            for m, k in [("M0", "cand0_gate0"), ("M1", "cand1_gate1")] for acc in ["A", "C"] for p in PERIODS}
        note("check", json.dumps(OUT["check_diag_vs_results"]))
    for acc in ["A", "C"]:
        note(f"2x2-{acc}", " | ".join(
            f"{k} " + " ".join(f"{p[:4]}:g{v[acc][p]['gate_mean'] * 100:+.2f}/cagr{v[acc][p]['cagr'] * 100:.1f}/mdd{v[acc][p]['mdd'] * 100:.1f}"
                               for p in PERIODS) for k, v in cells.items()))
        note(f"dd-{acc}", " | ".join(f"{k} {v[acc]['dd_mtm']['peak']}->{v[acc]['dd_mtm']['trough']} "
                                     f"D{v[acc]['dd_mtm']['delisted_pct_capital'] * 100:+.1f} L{v[acc]['dd_mtm']['listed_pct_capital'] * 100:+.1f} "
                                     f"chk{v[acc]['dd_mtm']['check_sum_minus_nav_diff']:.1e}" for k, v in cells.items()))

    # 3. 재분류: G1(같은 후보, 합병 집합만 바뀜)·2-3·2-5
    ev1 = r1.evaluate(c1, mc1, 0.0045, PERIODS)
    da, _ = r1.delist_analysis(c1, mc1, dl2, X1["s"], ev1)
    OUT["reclass_delist"] = da
    for h in [0.05, 0.10]:
        OUT[f"reclass_G1_{int(h * 100)}"] = r1.strip(r1.evaluate(c1, r1.adjust_merger(mc1, merger2, h), 0.0045, PERIODS))
    del c1, mc1, ev1
    cx = r1.make_ctx(r1.panel_of(long, (U0 | D) - merger2), D)
    sx = next(i for i, d in enumerate(cx.p.dates) if d >= r1.BT_START)
    OUT["reclass_X1"] = r1.strip(r1.evaluate(cx, r1.run_rules(cx, sx, 60, True), 0.0045, PERIODS))
    OUT["merger_n"] = {"preregistered": len(merger1), "reclass": len(merger2)}
    del cx
    note("reclass", f"{json.dumps(OUT['reclass'], ensure_ascii=False)}"[:1800])
    for acc in ["A", "C"]:
        d = da[acc]
        note(f"reclass-{acc}", "X1 " + " ".join(f"{p[:4]}:m{OUT['reclass_X1'][acc][p]['trades']['mean'] * 100:+.2f}/cagr{OUT['reclass_X1'][acc][p]['pf']['cagr'] * 100:.1f}/mdd{OUT['reclass_X1'][acc][p]['pf']['mdd'] * 100:.1f}" for p in PERIODS)
             + f" G5 m{OUT['reclass_G1_5'][acc]['full']['trades']['mean'] * 100:+.2f} G10 m{OUT['reclass_G1_10'][acc]['full']['trades']['mean'] * 100:+.2f}"
             + f" bycat {json.dumps({k: [v['trades'], round((v['mean'] or 0) * 100, 2), v['held']] for k, v in d['by_cat'].items()}, ensure_ascii=False)}"
             + f" miss50 {json.dumps({k: round(v * 100, 3) if k != 'extra_trades' else round(v, 1) for k, v in d.get('missing50', {}).items()})}")
    note("gap", f"M0 {len(OUT['gap_M0'])} M1 {len(OUT['gap_M1'])} jump_exits {OUT['jump_exits']} dates_equal {OUT['dates_equal']} "
                f"rows {[[r['account'], r['code'], r['reason'], r['last_trade'], r['delisting_date'], r['gap_days'], r['halted_rows_after_last_trade']] for r in OUT['gap_M1']]}")
    Path(args.out, "post2.json").write_text(json.dumps(OUT, ensure_ascii=False, indent=1, default=str))
    Path("notices.txt").write_text("\n".join(NOTES) + "\n")
    print("\n".join(NOTES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
