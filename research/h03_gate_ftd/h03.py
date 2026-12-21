"""H-03 시장 판단 재시험: 게이트 vs FTD, 생존편향 없이 (연구 전용, 운영 코드와 무관).

설계는 README.md 1절(사전 등록). 엔진(minervini/)과 R1 코드(research/r1_survivorship/r1.py)는 import해서 부르기만 한다.
시장 판단은 후보 거래의 `gate` 표시만 바꾼다(신호·청산 경로·크기 규칙은 그대로). 진입 여부는 엔진 `portfolio.replay`가 정한다.

사용(GitHub Actions):
    python research/h03_gate_ftd/h03.py --target main --cache h03cache --out research/h03_gate_ftd [--page /tmp/page.html]
    python research/h03_gate_ftd/h03.py --target sens --cache h03cache --out research/h03_gate_ftd
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "research/r1_survivorship"))

import r1  # noqa: E402  (R1 데이터·처리 규칙, 수정 없이 복사)
from minervini import collect, config as K, ftd as FTD  # noqa: E402
from minervini.indicators import compute  # noqa: E402
from minervini.portfolio import max_drawdown, nav_series, replay  # noqa: E402

END_FIX = "2026-12-18"           # 끝 날짜 고정(수집일 2026-12-21의 미완성 막대 제외)
FTD_START = "2011-12-01"         # 엔진 daily.FTD_START와 같음
OPS_START = K.DATA_START         # 운영 엔진 창(2024-10-01)
SELECT = ("2016-01-01", "2021-12-31")
HELDOUT = ("2022-01-01", "2099-12-31")
PERIODS = {"select": SELECT, "heldout": HELDOUT, "full": ("2016-01-01", "2099-12-31")}
NOTICES: list[str] = []


def log(m):
    print(m, flush=True)


def notice(title, msg):
    NOTICES.append(f"::notice title={title}::{msg}")


# ------------------------------------------------------------------ 데이터
def load(cache: Path, meta: dict):
    long, listed, dl = r1.load_data(cache, meta)
    long = long[long["date"] <= END_FIX].copy()
    dl["DelistingDate"] = pd.to_datetime(dl["DelistingDate"])
    idx = {}
    for name, syms in [("KS11", ["^KS11", "KS11"]), ("KQ11", ["^KQ11", "KQ11"])]:
        fp = cache / f"idx_{name}.csv"
        if fp.exists():
            d = pd.read_csv(fp, index_col=0)
            meta[f"idx_{name}_source"] = (cache / f"idx_{name}.src").read_text().strip()
        else:
            d, err = None, None
            for s in syms:
                try:
                    d = collect.index_daily(s, FTD_START)
                    if d is not None and len(d) > 1000:
                        (cache / f"idx_{name}.src").write_text(s)
                        meta[f"idx_{name}_source"] = s
                        break
                except Exception as e:
                    err = f"{type(e).__name__}: {str(e)[:80]}"
                d = None
            if d is None:
                raise RuntimeError(f"index {name} failed: {err}")
            d = d[[c for c in ["Open", "High", "Low", "Close", "Volume"] if c in d.columns]]
            d.to_csv(fp)
        d.index = [str(x)[:10] for x in d.index]
        d = d[d.index <= END_FIX]
        idx[name] = d.astype(float)
        meta[f"idx_{name}_rows"] = [len(d), d.index[0], d.index[-1]]
    return long, listed, dl, idx


# ------------------------------------------------------------------ FTD 일별 상태
def ftd_series(df: pd.DataFrame, dd=FTD.DRAWDOWN, min_day=FTD.MIN_DAY, gain=FTD.MIN_GAIN, use_vol=True) -> pd.Series:
    """엔진 ftd.state()와 같은 상태 전이를 하루씩 기록한다. True = 상승 추세(open). 그날 종가까지의 정보만 쓴다."""
    close = df["Close"].astype(float).values
    low = df["Low"].astype(float).values if "Low" in df.columns else close
    vol = df["Volume"].astype(float).values if (use_vol and "Volume" in df.columns) else None
    st, peak, lo, day = "open", close[0], None, 0
    out = np.ones(len(close), bool)
    for i in range(1, len(close)):
        c, pc = close[i], close[i - 1]
        if st == "open":
            peak = max(peak, c)
            if c <= peak * (1 - dd):
                st, lo, day = "closed", low[i], 0
            out[i] = st == "open"
            continue
        if low[i] < lo:
            lo, day = low[i], 0
            out[i] = False
            continue
        if day == 0:
            day = 1 if c > pc else 0
        else:
            day += 1
        vol_ok = True if vol is None else vol[i] > vol[i - 1]
        if day >= min_day and c / pc - 1 >= gain and vol_ok:
            st, peak = "open", c
        out[i] = st == "open"
    return pd.Series(out, index=df.index)


def check_ftd(idx: dict) -> dict:
    """ftd_series = 엔진 ftd.state(접두 구간)인지 확인(기본값은 2015-06 이후 모든 날, 민감도 값은 20일마다)."""
    out = {}
    for name, d in idx.items():
        s = ftd_series(d)
        ks = [k for k in range(len(d)) if d.index[k] >= "2015-06-01"]
        bad = [d.index[k] for k in ks if FTD.state(d.iloc[: k + 1])["in_correction"] == bool(s.iloc[k])]
        o = {"checked": len(ks), "mismatch": len(bad), "first_bad": bad[:5],
             "events_match": FTD.state(d)["events"] == _events(s, d)}
        sens = {}
        for tag, kw, patch in [("dd06", dict(dd=0.06), ("DRAWDOWN", 0.06)), ("day3", dict(min_day=3), ("MIN_DAY", 3)),
                               ("g015", dict(gain=0.015), ("MIN_GAIN", 0.015))]:
            ss = ftd_series(d, **kw)
            old = getattr(FTD, patch[0])
            setattr(FTD, patch[0], patch[1])
            try:
                b = sum(FTD.state(d.iloc[: k + 1])["in_correction"] == bool(ss.iloc[k]) for k in ks[::20])
            finally:
                setattr(FTD, patch[0], old)
            sens[tag] = int(b)
        dnv = d.drop(columns=["Volume"])
        ss = ftd_series(d, use_vol=False)
        sens["novol"] = int(sum(FTD.state(dnv.iloc[: k + 1])["in_correction"] == bool(ss.iloc[k]) for k in ks[::20]))
        o["sens_mismatch_every20"] = sens
        o["open_share_2016"] = float(s[s.index >= "2016-01-01"].mean())
        o["state_end"] = FTD.state(d)
        o["state_end"].pop("events", None)
        out[name] = o
    return out


def _events(s: pd.Series, d: pd.DataFrame) -> list[str]:
    ev = []
    v = s.values
    for i in range(1, len(v)):
        if v[i - 1] and not v[i]:
            ev.append(f"{d.index[i]} 조정")
        elif not v[i - 1] and v[i]:
            ev.append(f"{d.index[i]} FTD")
    return [e for e in ev if e[:10] >= FTD.EVENTS_FROM]


def align(s: pd.Series, dates) -> np.ndarray:
    """지수 날짜 → 종목 패널 날짜(그날 이전 마지막 상태). 지수 자료가 없는 첫 구간은 열림으로 둔다."""
    x = s.astype(float).reindex(s.index.union(pd.Index(dates))).ffill().reindex(dates)
    return x.fillna(1.0).values.astype(bool)


# ------------------------------------------------------------------ 게이트 변형
def gate_parts(f, close: pd.DataFrame):
    """엔진 indicators.compute와 같은 nh·breadth 재료(임곗값 민감도·설계안 변형용). 엔진 값과 같은지 확인한다."""
    C = close
    nh = C >= C.rolling(252, min_periods=50).max()
    lead = f.rs >= 80
    nh_pct = (nh & lead).sum(axis=1) / lead.sum(axis=1).replace(0, np.nan) * 100
    elig = C.notna() & (C.notna().cumsum() >= 252)
    nh_full = (nh & elig).sum(axis=1) / elig.sum(axis=1).replace(0, np.nan) * 100
    return nh_pct, nh_full


def consec2(g: np.ndarray) -> np.ndarray:
    return g & np.concatenate([[False], g[:-1]])


def hysteresis(nh, br, open_nh=10.0, open_br=0.40, close_nh=5.0, close_br=0.35) -> np.ndarray:
    out = np.zeros(len(nh), bool)
    st = False
    for i in range(len(nh)):
        a, b = nh[i], br[i]
        if not st and a >= open_nh and b >= open_br:
            st = True
        elif st and (not (a >= close_nh) or not (b >= close_br)):
            st = False
        out[i] = st
    return out


# ------------------------------------------------------------------ 평가
def regate(cl, G: np.ndarray, code_ix: dict):
    """후보 거래의 gate 표시를 바꾼 복사본. 판단 시점 = 진입일 전날 종가(A: 돌파 전날, C: 셋업일) — 엔진과 같음."""
    out = []
    two = G.ndim == 2
    for t in cl:
        d = t.entry_idx - 1
        g = bool(G[d, code_ix[t.code]]) if two else bool(G[d])
        if g != t.gate:
            t = copy.copy(t)
            t.gate = g
        out.append(t)
    return out


def evaluate(cl, G, ctx, code_ix, cost, periods=PERIODS) -> dict:
    K.COST = cost
    dates = list(ctx.p.dates)
    close = ctx.f.close.values
    cg = regate(cl, G, code_ix)
    out = {}
    for pn, (lo, hi) in periods.items():
        s, e = r1.idx_range(dates, lo, hi)
        closed = [t for t in cg if s <= t.entry_idx <= e and t.status == "closed"]
        opn = [t for t in closed if t.gate]
        r = np.array([t.ret for t in opn])
        res = replay([t for t in cg if t.entry_idx <= e], s)
        rows = nav_series(res, close, code_ix, s, e + 1)
        navs = [x["nav"] for x in rows]
        yrs = (e + 1 - s) / 252
        cagr = (navs[-1] / K.CAPITAL) ** (1 / yrs) - 1
        mdd = max_drawdown(navs)
        rmdd = max_drawdown([K.CAPITAL] + [v for _, v in res.equity_events])
        tk = [p for p in res.positions if p.trade.status == "closed" and p.trade.exit_idx <= e]
        pr = np.array([p.trade.ret for p in tk])
        Gw = G[s - 1:e]
        if G.ndim == 2:
            m = ~np.isnan(close[s - 1:e])
            open_share = float((Gw & m).sum() / max(m.sum(), 1))
        else:
            open_share = float(Gw.mean())
        out[pn] = {"cand_all_n": len(closed), "cand_all_mean": float(np.mean([t.ret for t in closed])) if closed else None,
                   "open_n": len(opn), "open_mean": float(r.mean()) if len(r) else None,
                   "open_win": float((r > 0).mean()) if len(r) else None,
                   "entries": len(res.positions), "taken_mean": float(pr.mean()) if len(pr) else None,
                   "taken_win": float((pr > 0).mean()) if len(pr) else None,
                   "cagr": float(cagr), "mdd": float(mdd), "rmdd": float(rmdd),
                   "calmar": float(cagr / -mdd) if mdd < 0 else None,
                   "open_share": open_share, "exposure": float(np.mean([x["exposure"] for x in rows])),
                   "big_share": float(np.mean([p.size == K.SIZE_BIG for p in res.positions])) if res.positions else None}
    return out


def market_codes(listed, dl):
    m = dict(zip(listed["Code"], listed["Market"]))
    m.update({c: v for c, v in zip(dl["Code"], dl["Market"]) if c not in m})
    return m


def build_gates(ctx, codes_mkt, idx, long, universe, start=None, extra=True):
    """시장 판단 변형 모음. 1차원 = 날짜별, 2차원 = 날짜×종목(시장 분리)."""
    dates = list(ctx.p.dates)
    f = ctx.f
    G = {}
    base = f.gate_open.values.astype(bool)
    ks = align(ftd_series(idx["KS11"]), dates)
    kq = align(ftd_series(idx["KQ11"]), dates)
    F = ks & kq
    G["none"] = np.ones(len(dates), bool)
    G["A_gate"] = base
    G["B_ftd"] = F
    G["C_and"] = base & F
    G["D_or"] = base | F
    G["B_ftd_any"] = ks | kq
    G["B_ftd_ks"] = ks
    chk = {}
    if extra:
        # 시장 분리: 각 시장 종목만으로 compute(RS 순위·신고가 비율·20일선 위 비율이 그 시장 안에서), FTD는 그 시장 지수
        cols = list(ctx.p.codes)
        is_kq = np.array([str(codes_mkt.get(c, "")).startswith("KOSDAQ") for c in cols])
        gm = np.zeros((len(dates), len(cols)), bool)
        fm = np.zeros((len(dates), len(cols)), bool)
        share = {}
        for mk, sel in [("KOSPI", ~is_kq), ("KOSDAQ", is_kq)]:
            sub = [c for c, s in zip(cols, sel) if s]
            fs = compute(r1.panel_of(long, set(sub), start))
            g = fs.gate_open.reindex(dates).fillna(False).values.astype(bool)
            gm[:, sel] = g[:, None]
            fm[:, sel] = (kq if mk == "KOSDAQ" else ks)[:, None]
            share[mk] = {"stocks": int(sel.sum()), "gate_open_share_2016": float(g[np.array(dates) >= "2016-01-01"].mean())}
        chk["market_split"] = share
        G["A_gate_mkt"] = gm
        G["B_ftd_mkt"] = fm
        G["C_and_mkt"] = gm & fm
        G["D_or_mkt"] = gm | fm
        # 설계안 실험군(기준선 아님): 20일선 위 60%, 신고가 비율 분모 = 252일 이상 거래 종목 전체
        nh_pct, nh_full = gate_parts(f, f.close)
        chk["nh_pct_recalc_maxdiff"] = float(np.nanmax(np.abs(nh_pct.values - f.nh_pct.values)))
        br = f.breadth.values
        nh = f.nh_pct.values
        nf = nh_full.values
        G["X_b60"] = (nh >= K.GATE_NH_PCT) & (br >= 0.60)
        G["X_fullden"] = (nf >= K.GATE_NH_PCT) & (br >= K.GATE_BREADTH)
        G["X_fullden_b60"] = (nf >= K.GATE_NH_PCT) & (br >= 0.60)
        G["X_g2_consec"] = consec2(base)
        G["X_g3_hyst"] = hysteresis(nh, br)
        chk["nh_full_median_2016"] = float(np.nanmedian(nf[np.array(dates) >= "2016-01-01"]))
    return G, chk


def sens_gates(ctx, idx):
    dates = list(ctx.p.dates)
    f = ctx.f
    nh, br = f.nh_pct.values, f.breadth.values
    out = {}
    for v in [5.0, 7.5, 12.5, 15.0]:
        out[f"gate_nh{v:g}"] = ("gate", (nh >= v) & (br >= K.GATE_BREADTH))
    for v in [0.30, 0.35, 0.45, 0.50]:
        out[f"gate_br{int(v * 100)}"] = ("gate", (nh >= K.GATE_NH_PCT) & (br >= v))
    for tag, kw in [("ftd_dd06", dict(dd=0.06)), ("ftd_dd10", dict(dd=0.10)), ("ftd_day3", dict(min_day=3)),
                    ("ftd_day5", dict(min_day=5)), ("ftd_g010", dict(gain=0.010)), ("ftd_g015", dict(gain=0.015)),
                    ("ftd_novol", dict(use_vol=False))]:
        out[tag] = ("ftd", align(ftd_series(idx["KS11"], **kw), dates) & align(ftd_series(idx["KQ11"], **kw), dates))
    return out


# ------------------------------------------------------------------ 단계 ②: 운영 값 대조
def parse_page(path: str | None) -> list[dict] | None:
    if not path or not Path(path).exists() or Path(path).stat().st_size < 100:
        return None
    h = Path(path).read_text(encoding="utf-8", errors="replace")
    i = h.find("시장 게이트 최근 20거래일")
    if i < 0:
        return None
    seg = h[i: i + 20000]
    rows = re.findall(r"<tr><td>(\d{4}-\d{2}-\d{2})</td><td>([\d.]+)%</td><td>([\d.]+)%</td><td>(열림|닫힘)</td></tr>", seg)
    return [{"date": d, "nh_pct": float(a), "breadth": float(b) / 100, "open": o == "열림"} for d, a, b, o in rows]


def step2(long, U0, page_rows, ops_csv: Path) -> dict:
    out = {}
    ops = pd.read_csv(ops_csv, dtype={"as_of": str})
    for tag, start in [("ops_window", OPS_START), ("full_window", None)]:
        f = compute(r1.panel_of(long, U0, start))
        last = list(f.nh_pct.index[-20:])
        mine = {d: {"nh_pct": float(f.nh_pct.loc[d]), "breadth": float(f.breadth.loc[d]),
                    "open": bool(f.gate_open.loc[d])} for d in last}
        o = {"last20": [last[0], last[-1]]}
        if page_rows:
            cmp = []
            for r in page_rows:
                m = mine.get(r["date"])
                if m is None:
                    continue
                cmp.append({"date": r["date"], "page_nh": r["nh_pct"], "mine_nh": round(m["nh_pct"], 2),
                            "page_br": round(r["breadth"] * 100, 1), "mine_br": round(m["breadth"] * 100, 2),
                            "page_open": r["open"], "mine_open": m["open"]})
            o["page"] = {"rows": len(page_rows), "compared": len(cmp),
                         "open_match": sum(c["page_open"] == c["mine_open"] for c in cmp),
                         "nh_absdiff_max": max((abs(c["page_nh"] - c["mine_nh"]) for c in cmp), default=None),
                         "br_absdiff_max_pp": max((abs(c["page_br"] - c["mine_br"]) for c in cmp), default=None),
                         "within_rounding": sum(abs(c["page_nh"] - c["mine_nh"]) <= 0.051 and abs(c["page_br"] - c["mine_br"]) <= 0.051
                                                for c in cmp),
                         "rows_detail": cmp}
        cmp = []
        for _, r in ops.iterrows():
            d = r["as_of"]
            if d in f.nh_pct.index:
                cmp.append({"date": d, "gen": r["generated_kst"], "ops_nh": round(r["nh_pct"], 3),
                            "mine_nh": round(float(f.nh_pct.loc[d]), 3), "ops_br": round(r["breadth"] * 100, 2),
                            "mine_br": round(float(f.breadth.loc[d]) * 100, 2), "ops_open": bool(r["open"]),
                            "mine_open": bool(f.gate_open.loc[d])})
        o["ledger"] = {"compared": len(cmp), "open_match": sum(c["ops_open"] == c["mine_open"] for c in cmp),
                       "nh_absdiff_max": max(abs(c["ops_nh"] - c["mine_nh"]) for c in cmp) if cmp else None,
                       "nh_absdiff_median": float(np.median([abs(c["ops_nh"] - c["mine_nh"]) for c in cmp])) if cmp else None,
                       "br_absdiff_max_pp": max(abs(c["ops_br"] - c["mine_br"]) for c in cmp) if cmp else None,
                       "rows_detail": cmp}
        out[tag] = o
    return out


# ------------------------------------------------------------------ 실행
def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="main", choices=["main", "sens"])
    ap.add_argument("--cache", default="h03cache")
    ap.add_argument("--out", default="research/h03_gate_ftd")
    ap.add_argument("--page", default=None)
    args = ap.parse_args(argv)
    T0 = time.time()
    meta = {"run_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "target": args.target,
            "engine_cost": K.COST, "end_fix": END_FIX}
    cache = Path(args.cache)
    long, listed, dl, idx = load(cache, meta)
    U0 = set(listed["Code"])
    D = set(dl["Code"])
    U1 = U0 | D
    cm = market_codes(listed, dl)
    meta["n_U0"], meta["n_D"] = len(U0), len(D)
    meta["long_last_date"] = str(long["date"].max())
    log(f"data {time.time() - T0:.0f}s")
    R = {}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.target == "main":
        meta["ftd_check"] = check_ftd(idx)
        log(f"ftd check {time.time() - T0:.0f}s")
        page_rows = parse_page(args.page)
        meta["page_rows"] = None if page_rows is None else len(page_rows)
        R["step2"] = step2(long, U0, page_rows, HERE / "ops_gate_summary.csv")
        log(f"step2 {time.time() - T0:.0f}s")

        # 단계 ③ 재현: U0, 엔진 그대로, 2015-01-01부터, 비용 0.25% (plan §2·entry-timing 표 조건)
        c = r1.make_ctx(r1.panel_of(long, U0, r1.REPRO_START), set())
        s = next(i for i, d in enumerate(c.p.dates) if d >= "2016-01-01")
        cands = r1.run_engine(c, s)
        cix = {k: j for j, k in enumerate(c.p.codes)}
        G, _ = build_gates(c, cm, idx, long, U0, r1.REPRO_START, extra=False)
        meta["regate_check_R0"] = {a: all(t.gate == regate([t], G["A_gate"], cix)[0].gate for t in cl) for a, cl in cands.items()}
        R["S3_U0_raw_025"] = {a: {v: evaluate(cl, G[v], c, cix, 0.0025) for v in ["none", "A_gate", "B_ftd", "B_ftd_any"]}
                              for a, cl in cands.items()}
        del c, cands
        log(f"S3 U0 {time.time() - T0:.0f}s")

        for u, codes in [("U1", U1), ("U0", U0)]:
            c = r1.make_ctx(r1.panel_of(long, codes), D)
            dates = list(c.p.dates)
            s = next(i for i, d in enumerate(dates) if d >= "2016-01-01")
            cands = r1.run_rules(c, s, 60, True)
            cix = {k: j for j, k in enumerate(c.p.codes)}
            G, chk = build_gates(c, cm, idx, long, codes, None, extra=True)
            meta[f"gates_{u}"] = chk
            meta[f"regate_check_{u}"] = {a: all(t.gate == regate([t], G["A_gate"], cix)[0].gate for t in cl)
                                         for a, cl in cands.items()}
            meta[f"open_share_{u}"] = {k: float(v[s - 1:].mean()) for k, v in G.items() if v.ndim == 1}
            if u == "U1":
                R["S3_U1_rules_025"] = {a: {v: evaluate(cl, G[v], c, cix, 0.0025) for v in ["none", "A_gate", "B_ftd", "B_ftd_any"]}
                                        for a, cl in cands.items()}
                names = list(G)
            else:
                names = ["none", "A_gate", "B_ftd", "C_and", "D_or", "A_gate_mkt", "B_ftd_mkt", "C_and_mkt", "D_or_mkt"]
            R[f"S5_{u}_rules_045"] = {a: {v: evaluate(cl, G[v], c, cix, 0.0045) for v in names} for a, cl in cands.items()}
            del c, cands
            log(f"S5 {u} {time.time() - T0:.0f}s")
        fn = "results_main"
    else:
        c = r1.make_ctx(r1.panel_of(long, U1), D)
        dates = list(c.p.dates)
        s = next(i for i, d in enumerate(dates) if d >= "2016-01-01")
        cands = r1.run_rules(c, s, 60, True)
        cix = {k: j for j, k in enumerate(c.p.codes)}
        G, _ = build_gates(c, cm, idx, long, U1, None, extra=False)
        per = {k: PERIODS[k] for k in ["select", "heldout"]}
        R["base"] = {a: {v: evaluate(cl, G[v], c, cix, 0.0045, per) for v in ["A_gate", "B_ftd"]} for a, cl in cands.items()}
        SG = sens_gates(c, idx)
        meta["open_share_sens"] = {k: float(v[s - 1:].mean()) for k, (_, v) in SG.items()}
        R["sens"] = {a: {k: {"kind": kind, **evaluate(cl, g, c, cix, 0.0045, per)} for k, (kind, g) in SG.items()}
                     for a, cl in cands.items()}
        fn = "results_sens"
        log(f"sens {time.time() - T0:.0f}s")
    K.COST = meta["engine_cost"]
    meta["elapsed_sec"] = round(time.time() - T0)
    (out / f"{fn}.json").write_text(json.dumps({"meta": meta, "results": R}, ensure_ascii=False, indent=1, default=str))
    (out / f"{fn}.md").write_text(render(meta, R))
    emit(meta, R)
    Path("notices.txt").write_text("\n".join(NOTICES) + "\n")
    print("\n".join(NOTICES))
    return 0


# ------------------------------------------------------------------ 출력
def pc(x, d=1, sign=False):
    if x is None:
        return "-"
    return f"{x * 100:+.{d}f}%" if sign else f"{x * 100:.{d}f}%"


def table(block: dict, periods) -> list[str]:
    L = ["| 변형 | 구간 | 허용 후보 n | 허용 후보 평균 | 진입 | 진입 평균 | CAGR | MDD(평가) | MDD(청산) | Calmar | 판단 열림 | 평균 노출 |",
         "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for v, o in block.items():
        for p in periods:
            if p not in o:
                continue
            x = o[p]
            cal = "-" if x["calmar"] is None else f"{x['calmar']:.2f}"
            L.append(f"| {v} | {p} | {x['open_n']} | {pc(x['open_mean'], 2, True)} | {x['entries']} | {pc(x['taken_mean'], 2, True)} | "
                     f"{pc(x['cagr'])} | {pc(x['mdd'])} | {pc(x['rmdd'])} | {cal} | {pc(x['open_share'], 0)} | {pc(x['exposure'], 0)} |")
    return L


def render(meta, R) -> str:
    L = [f"# H-03 결과 ({meta['target']}, 자동 생성)", "", "```", json.dumps({k: v for k, v in meta.items()
                                                                              if k not in ("jump_event_list_U1",)},
                                                                             ensure_ascii=False, indent=1, default=str)[:20000], "```", ""]
    for name, blk in R.items():
        if name == "step2":
            L += ["## step2", "", "```", json.dumps(blk, ensure_ascii=False, indent=1)[:30000], "```", ""]
            continue
        for acc in ["A", "C"]:
            if acc not in blk:
                continue
            L += [f"## {name} — {acc} 계좌", ""] + table(blk[acc], ["select", "heldout", "full"]) + [""]
    return "\n".join(L)


def emit(meta, R):
    def short(x):
        return (f"n{x['open_n']} m{(x['open_mean'] or 0) * 100:+.2f} e{x['entries']} c{x['cagr'] * 100:.1f} "
                f"d{x['mdd'] * 100:.1f} r{x['rmdd'] * 100:.1f} k{(x['calmar'] or 0):.2f} o{x['open_share'] * 100:.0f}")
    if meta["target"] == "main":
        s2 = R["step2"]
        for tag, o in s2.items():
            pg = o.get("page", {})
            lg = o["ledger"]
            notice(f"step2-{tag}", f"page rows {meta['page_rows']} cmp {pg.get('compared')} openmatch {pg.get('open_match')} "
                                   f"round {pg.get('within_rounding')} nhmax {pg.get('nh_absdiff_max')} brmax {pg.get('br_absdiff_max_pp')} | "
                                   f"ledger cmp {lg['compared']} openmatch {lg['open_match']} nhmax {lg['nh_absdiff_max']} "
                                   f"nhmed {lg['nh_absdiff_median']} brmax {lg['br_absdiff_max_pp']}")
        fc = meta["ftd_check"]
        notice("ftd", " | ".join(f"{k} chk{v['checked']} bad{v['mismatch']} ev{v['events_match']} sens{v['sens_mismatch_every20']} "
                                 f"open{v['open_share_2016'] * 100:.0f}" for k, v in fc.items())
               + f" | regate {meta.get('regate_check_R0')} {meta.get('regate_check_U1')} {meta.get('regate_check_U0')}")
        for sc in ["S3_U0_raw_025", "S3_U1_rules_025", "S5_U1_rules_045", "S5_U0_rules_045"]:
            for acc in ["A", "C"]:
                blk = R[sc][acc]
                keys = [k for k in ["none", "A_gate", "B_ftd", "C_and", "D_or"] if k in blk] if sc.startswith("S5") else list(blk)
                for p in ["select", "heldout"]:
                    notice(f"{sc}-{acc}-{p}", " | ".join(f"{k} {short(blk[k][p])}" for k in keys))
        for acc in ["A", "C"]:
            blk = R["S5_U1_rules_045"][acc]
            for grp, keys in [("mkt", ["A_gate_mkt", "B_ftd_mkt", "C_and_mkt", "D_or_mkt", "B_ftd_any", "B_ftd_ks"]),
                              ("exp", ["X_b60", "X_fullden", "X_fullden_b60", "X_g2_consec", "X_g3_hyst"])]:
                for p in ["select", "heldout"]:
                    notice(f"U1-{grp}-{acc}-{p}", " | ".join(f"{k} {short(blk[k][p])}" for k in keys))
            blk = R["S5_U0_rules_045"][acc]
            for p in ["select", "heldout"]:
                notice(f"U0-mkt-{acc}-{p}", " | ".join(f"{k} {short(blk[k][p])}" for k in ["A_gate_mkt", "B_ftd_mkt", "C_and_mkt", "D_or_mkt"]))
        notice("gates", json.dumps({k: meta.get(k) for k in ["gates_U1", "gates_U0", "open_share_U1"]}, ensure_ascii=False)[:1800])
    else:
        for acc in ["A", "C"]:
            for p in ["select", "heldout"]:
                b = R["base"][acc]
                notice(f"sens-base-{acc}-{p}", " | ".join(f"{k} {short(b[k][p])}" for k in b))
                items = list(R["sens"][acc].items())
                for h, part in [(1, items[:8]), (2, items[8:])]:
                    notice(f"sens{h}-{acc}-{p}", " | ".join(f"{k} {short(v[p])}" for k, v in part))
    notice("meta", f"elapsed {meta['elapsed_sec']}s last {meta['long_last_date']} U0 {meta['n_U0']} D {meta['n_D']} "
                   f"idx {meta.get('idx_KS11_source')} {meta.get('idx_KS11_rows')} {meta.get('idx_KQ11_rows')} cache {meta.get('data_from_cache')}")


if __name__ == "__main__":
    raise SystemExit(main())
