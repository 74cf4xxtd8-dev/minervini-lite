"""R1 본 시험: 상장폐지 종목을 넣은 생존편향 제거 재시험 (연구 전용, 운영 코드와 무관).

설계는 README.md 1절(사전 등록). 엔진(minervini/)은 import해서 부르기만 한다.
후보 루프(candidates_a/c)만 같은 내용으로 다시 쓰고 후처리 고리를 넣는다. 고리 없이 엔진과 거래가 같은지 실행 안에서 확인한다.

사용(GitHub Actions):
    python research/r1_survivorship/r1.py --cache r1cache --out research/r1_survivorship
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import datetime as dt
import importlib.util
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from minervini import collect, config as K  # noqa: E402
from minervini.daily import build_panel  # noqa: E402
from minervini.indicators import Panel, compute  # noqa: E402
from minervini.portfolio import max_drawdown, nav_series, replay  # noqa: E402
from minervini.trades import Arrays, Trade, arrays, c_orders, candidates_a, candidates_c, path_a, path_c  # noqa: E402
from minervini.universe import MARKETS, common_stocks  # noqa: E402

_spec = importlib.util.spec_from_file_location("r1probe", ROOT / "research/r1_delisted/probe.py")
_probe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_probe)
classify = _probe.classify  # 사전 조사와 같은 사유 분류

FETCH_START = "20140101"
REPRO_START = "2015-01-01"
BT_START = "2016-01-01"
SUB1 = ("2016-01-01", "2021-12-31")
SUB2 = ("2022-01-01", "2099-12-31")
JUMP = 0.30
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
MERGER = "합병·주식교환"
BAD = "부실·관리종목"
NOTICES: list[str] = []


def log(msg):
    print(msg, flush=True)


def notice(title, msg):
    NOTICES.append(f"::notice title={title}::{msg}")


# ------------------------------------------------------------------ 데이터
def sisejson(code: str, start: str, end: str) -> pd.DataFrame:
    url = (f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1"
           f"&startTime={start}&endTime={end}&timeframe=day")
    last = None
    for k in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            rows = re.findall(r'\["(\d{8})",\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)', r.text)
            df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
            if len(df) == 0:
                return df
            df["Date"] = pd.to_datetime(df["Date"], format="%Y%m%d")
            return df.set_index("Date").astype(float).sort_index()
        except Exception as e:  # 네트워크
            last = e
            time.sleep(1 + k)
    raise RuntimeError(f"{code}: {last}")


def norm_market(m: str) -> str:
    s = str(m).strip()
    if "GLOBAL" in s.upper() or "글로벌" in s:
        return "KOSDAQ GLOBAL"
    if "KONEX" in s.upper() or "코넥스" in s:
        return "KONEX"
    if "KOSDAQ" in s.upper() or "코스닥" in s:
        return "KOSDAQ"
    if "KOSPI" in s.upper() or "유가" in s:
        return "KOSPI"
    return s


def delisting_raw() -> pd.DataFrame:
    try:
        import FinanceDataReader as fdr
        d = fdr.StockListing("KRX-DELISTING")
        if len(d):
            d.attrs["source"] = "fdr.StockListing('KRX-DELISTING')"
            return d
    except Exception as e:  # 캐시로
        log(f"FDR delisting 실패: {e}")
    d = collect.cached_listing("delisting", days_back=40)
    d.attrs["source"] = f"github cache {d.attrs.get('listing_date')}"
    return d


def load_data(cache: Path, meta: dict):
    cache.mkdir(parents=True, exist_ok=True)
    fp, fl, fd = cache / "prices.csv.gz", cache / "listed.csv", cache / "delisted.csv"
    if fp.exists() and fl.exists() and fd.exists():
        meta["data_from_cache"] = True
        long = pd.read_csv(fp, dtype={"code": str})
        listed = pd.read_csv(fl, dtype={"Code": str})
        dl = pd.read_csv(fd, dtype={"Code": str})
        meta.update(json.loads((cache / "data_meta.json").read_text()))
        return long, listed, dl
    meta["data_from_cache"] = False
    dm = {}
    lst = collect.listing()
    listed = common_stocks(lst)
    dm["listing_fallback"] = lst.attrs.get("fallback", "")
    raw = delisting_raw()
    dm["delisting_source"] = raw.attrs.get("source")
    dm["delisting_rows"] = int(len(raw))
    d = raw.copy()
    d["DelistingDate"] = pd.to_datetime(d["DelistingDate"], errors="coerce")
    d = d[d["DelistingDate"] >= pd.Timestamp(BT_START)]
    dm["delisting_market_values"] = {str(k): int(v) for k, v in d["Market"].astype(str).value_counts().items()}
    d = d.rename(columns={"Symbol": "Code"})
    d["Code"] = d["Code"].astype(str).str.zfill(6)
    d["Market"] = d["Market"].map(norm_market)
    cs = common_stocks(d)
    d = d.drop_duplicates("Code", keep="last").set_index("Code")
    cs = cs.assign(DelistingDate=d.loc[cs["Code"], "DelistingDate"].values,
                   Reason=d.loc[cs["Code"], "Reason"].astype(str).values)
    dm["delisted_after_2016_rows"] = int(len(d))
    dm["delisted_common"] = int(len(cs))
    overlap = cs["Code"].isin(set(listed["Code"]))
    dm["delisted_also_listed_now"] = cs.loc[overlap, ["Code", "Name"]].values.tolist()
    cs = cs[~overlap].reset_index(drop=True)
    cs["cat"] = cs["Reason"].map(classify)
    dm["delisted_used"] = int(len(cs))
    dm["delisted_by_cat"] = {k: int(v) for k, v in cs["cat"].value_counts().items()}

    end = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).strftime("%Y%m%d")
    codes = sorted(set(listed["Code"]) | set(cs["Code"]))
    t0 = time.time()
    failed = {}

    def one(c):
        try:
            return c, sisejson(c, FETCH_START, end), None
        except Exception as e:
            return c, None, str(e)[:120]

    frames = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for c, df, err in ex.map(one, codes):
            if err:
                failed[c] = err
            else:
                frames[c] = df
    dm["fetch_seconds"] = round(time.time() - t0)
    dm["fetch_failed"] = failed
    dm["fetch_empty"] = sorted(c for c, f in frames.items() if f is None or len(f) == 0)
    # 코드 재사용 의심: 폐지일 + 10일 뒤까지 이어지는 상장폐지 종목 → 폐지일 뒤 행을 버린다
    trunc = []
    for _, r in cs.iterrows():
        f = frames.get(r["Code"])
        if f is not None and len(f) and f.index.max() > r["DelistingDate"] + pd.Timedelta(days=10):
            trunc.append([r["Code"], r["Name"], str(f.index.max().date()), str(r["DelistingDate"].date())])
            frames[r["Code"]] = f[f.index <= r["DelistingDate"]]
    dm["delisted_truncated"] = trunc
    gaps = []
    for _, r in cs.iterrows():
        f = frames.get(r["Code"])
        if f is not None and len(f):
            gaps.append((r["DelistingDate"] - f.index.max()).days)
    dm["delist_gap_days"] = {"n": len(gaps), "median": float(np.median(gaps)) if gaps else None,
                             "max": int(max(gaps)) if gaps else None, "over10": int(sum(g > 10 for g in gaps))}
    dm["fetch_end"] = end
    long = collect.to_long(frames)
    long.to_csv(fp, index=False, compression="gzip")
    listed.to_csv(fl, index=False)
    cs.to_csv(fd, index=False)
    (cache / "data_meta.json").write_text(json.dumps(dm, ensure_ascii=False, default=str))
    meta.update(dm)
    return long, listed, cs


# ------------------------------------------------------------------ 처리 규칙 0: 거래정지 행 O/H/L
def suspended_ohl(long: pd.DataFrame, delisted: set) -> dict:
    s = long[(long["volume"] == 0) & (long["close"] > 0)]
    def share(x):
        return round(float(x.mean()), 4) if len(x) else None
    out = {"rows": int(len(s)), "rows_all": int(len(long)),
           "open0": share(s["open"] == 0), "high0": share(s["high"] == 0), "low0": share(s["low"] == 0),
           "open_eq_close": share(s["open"] == s["close"]), "high_eq_close": share(s["high"] == s["close"]),
           "low_eq_close": share(s["low"] == s["close"]),
           "ohlc_all_equal": share((s["open"] == s["close"]) & (s["high"] == s["close"]) & (s["low"] == s["close"]))}
    sample = {}
    for c in ["111610", "139050", "176440", "117930", "290380", "046070"]:
        g = s[s["code"] == c]
        if len(g):
            sample[c] = {"rows": int(len(g)), "open0": int((g["open"] == 0).sum()), "low0": int((g["low"] == 0).sum()),
                         "all_eq_close": int(((g["open"] == g["close"]) & (g["high"] == g["close"])
                                              & (g["low"] == g["close"])).sum())}
    out["sample"] = sample
    # 거래 있는 날의 시가 0
    t = long[long["volume"] > 0]
    out["traded_open0_share"] = share(t["open"] == 0)
    return out


# ------------------------------------------------------------------ 처리 규칙 적용 도구
@dataclasses.dataclass
class Ctx:
    p: Panel
    f: object
    a_raw: Arrays
    a_x: Arrays            # 거래정지일 O/H/L/C를 비운 청산용 배열
    events: list           # 열별 급변 사건 행 번호(정렬)
    last_valid: np.ndarray  # 열별 마지막 거래일(비운 배열 기준)
    delisted: np.ndarray    # 열별 상장폐지 여부
    n: int


def make_ctx(p: Panel, delisted_codes: set) -> Ctx:
    f = compute(p)
    a = arrays(p, f)
    V = p.volume.values.astype(float)
    susp = ~(V > 0)
    o, h, l, c = (x.copy() for x in (a.o, a.h, a.l, a.c))
    for x in (o, h, l, c):
        x[susp] = np.nan
    ax = Arrays(o=o, h=h, l=l, c=c, m50=a.m50)
    # 급변 사건: 직전 행 거래 없음 + 재개일 |종가/직전 종가−1| > 30%
    C = p.close.where(p.close > 0)
    prevC = C.ffill().shift(1).values
    prev_susp = np.vstack([np.ones((1, V.shape[1]), bool), susp[:-1]])
    with np.errstate(invalid="ignore", divide="ignore"):
        jump = (~susp) & prev_susp & (np.abs(C.values / prevC - 1) > JUMP) & ~np.isnan(prevC)
    events = [np.where(jump[:, j])[0] for j in range(V.shape[1])]
    valid = ~np.isnan(c)
    n = c.shape[0]
    last_valid = np.array([np.where(valid[:, j])[0][-1] if valid[:, j].any() else -1 for j in range(c.shape[1])])
    dl = np.array([code in delisted_codes for code in p.codes])
    return Ctx(p, f, a, ax, events, last_valid, dl, n)


def block_features(ctx: Ctx, N: int | None):
    f = ctx.f
    if N is None:
        return f
    blk = np.zeros(f.first_a.shape, bool)
    for j, ev in enumerate(ctx.events):
        for e in ev:
            blk[max(0, e - N): e + N + 1, j] = True
    return dataclasses.replace(f, first_a=f.first_a & ~blk, setup_c=f.setup_c & ~blk)


def make_hook(ctx: Ctx, jump_on: bool):
    a = ctx.a_x
    valid = ~np.isnan(a.c)

    def px_open(q, j):
        return a.o[q, j] if a.o[q, j] > 0 else a.c[q, j]

    def hook(t: Trade, j: int) -> Trade:
        max_q = t.entry_idx + K.MAX_HOLD
        # 120일 한도가 정지 중에 참 → 재개 첫날 시가. 재개가 없으면 상장폐지(마지막 종가) 또는 정지 상태로 끝
        if t.status == "closed" and t.reason == "time" and t.exit_idx < max_q:
            nxt = np.where(valid[max_q + 1:, j])[0] if max_q + 1 < ctx.n else np.array([], int)
            if len(nxt):
                r = max_q + 1 + int(nxt[0])
                t.exit_idx, t.exit_px, t.reason, t.last_idx = r, px_open(r, j), "time_resume", r
            elif ctx.delisted[j]:
                t.reason = "delist"
            else:
                t.reason = "time_halted"
        # 상장폐지로 데이터가 끝난 열린 거래 → 마지막 거래일 종가
        if t.status == "open" and ctx.delisted[j] and 0 <= ctx.last_valid[j] < ctx.n - 1:
            lv = int(max(ctx.last_valid[j], t.entry_idx))
            t.status, t.exit_idx, t.exit_px, t.reason, t.last_idx = "closed", lv, \
                (a.c[lv, j] if not np.isnan(a.c[lv, j]) else t.entry_px), "delist", lv
        # 급변 사건일에 보유 중이면 그날 시가
        if jump_on:
            end = t.exit_idx if t.status == "closed" else ctx.n - 1
            ev = [e for e in ctx.events[j] if t.entry_idx < e <= end]
            if ev:
                e = int(ev[0])
                if t.half_idx is not None and t.half_idx >= e:
                    t.half_idx, t.r1 = None, None
                # 사후 수정(독립 검토 5, 2026-12-21): 사건일 시가는 미수정(감자·병합 뒤) 가격 단위일 수 있어
                # 진입가와 비교할 수 없다. 사건 직전 마지막 유효 종가로 판다. 본 결과(1차 실행)에서 이 청산은 0건이라 수치는 같다.
                pv = np.where(valid[:e, j])[0]
                px = float(a.c[int(pv[-1]), j]) if len(pv) else t.entry_px
                t.status, t.exit_idx, t.exit_px, t.reason, t.last_idx = "closed", e, px, "jump", e
        return t

    return hook


def cands_a(ctx: Ctx, f, a: Arrays, start_idx: int, hook=None) -> list[Trade]:
    """엔진 candidates_a와 같은 루프 + 후처리 고리."""
    first = f.first_a.values
    rs = f.rs.values
    gate_prev = f.gate_open.shift(1, fill_value=False).values.astype(bool)
    codes = ctx.p.codes
    out = []
    for i in range(max(start_idx, 1), a.n):
        for j in np.where(first[i])[0]:
            t = path_a(a, j, codes[j], i, float(rs[i, j]), bool(gate_prev[i]))
            if not (t.entry_px > 0):
                continue
            out.append(hook(t, j) if hook else t)
    return out


def cands_c(ctx: Ctx, f, a: Arrays, hook=None) -> list[Trade]:
    """엔진 candidates_c와 같은 루프 + 후처리 고리(재진입 차단은 후처리된 청산일 기준)."""
    gate = f.gate_open.values.astype(bool)
    codes = ctx.p.codes
    nxt = np.zeros(len(codes), dtype=np.int64)
    out = []
    for t_idx in range(0, a.n - 1):
        k = t_idx + 1
        for j, piv, rs in c_orders(f, t_idx):
            if k < nxt[j]:
                continue
            tr = path_c(a, j, codes[j], t_idx, piv, rs, bool(gate[t_idx]))
            if tr is None:
                continue
            if hook:
                tr = hook(tr, j)
            nxt[j] = tr.exit_idx + 1 if tr.status == "closed" else a.n + 10**6
            out.append(tr)
    return out


def same_trades(x: list[Trade], y: list[Trade]) -> bool:
    key = lambda t: (t.code, t.entry_idx, t.status, t.exit_idx, round(t.exit_px or 0, 6), t.reason, t.half_idx)
    return len(x) == len(y) and [key(t) for t in x] == [key(t) for t in y]


# ------------------------------------------------------------------ 지표
def trade_stats(ts: list[Trade]) -> dict:
    r = np.array([t.ret for t in ts], float)
    if len(r) == 0:
        return {"n": 0}
    w, lo = r[r > 0], r[r <= 0]
    wr = float(np.mean(r > 0))
    aw = float(w.mean()) if len(w) else 0.0
    al = float(lo.mean()) if len(lo) else 0.0
    g = np.array([t.ret for t in ts if t.gate], float)
    return {"n": int(len(r)), "win": wr, "mean": float(r.mean()), "median": float(np.median(r)),
            "avg_win": aw, "avg_loss": al, "payoff": (aw / -al) if al < 0 else None,
            "expectancy": wr * aw + (1 - wr) * al, "gate_n": int(len(g)),
            "gate_mean": float(g.mean()) if len(g) else None}


def idx_range(dates, lo, hi):
    s = next((i for i, d in enumerate(dates) if d >= lo), len(dates))
    e = max(i for i, d in enumerate(dates) if d <= hi)
    return s, e


def portfolio(cands, close, code_ix, dates, s, e) -> dict:
    cl = [t for t in cands if t.entry_idx <= e]
    res = replay(cl, s)
    rows = nav_series(res, close, code_ix, s, e + 1)
    navs = np.array([r["nav"] for r in rows])
    yrs = (e + 1 - s) / 252
    taken = [p for p in res.positions if p.trade.status == "closed" and p.trade.exit_idx <= e]
    pr = np.array([p.trade.ret for p in taken])
    return {"cagr": float((navs[-1] / K.CAPITAL) ** (1 / yrs) - 1), "mdd": float(max_drawdown(list(navs))),
            "entries": len(res.positions), "taken_closed": len(taken),
            "taken_win": float(np.mean(pr > 0)) if len(pr) else None,
            "taken_mean": float(pr.mean()) if len(pr) else None,
            "big_share": float(np.mean([p.size == K.SIZE_BIG for p in res.positions])) if res.positions else None,
            "_res": res}


def evaluate(ctx: Ctx, cands: dict, cost: float, periods: dict) -> dict:
    K.COST = cost
    dates = list(ctx.p.dates)
    close = ctx.f.close.values
    code_ix = {c: k for k, c in enumerate(ctx.p.codes)}
    out = {}
    for acc, cl in cands.items():
        o = {}
        for pname, (lo, hi) in periods.items():
            s, e = idx_range(dates, lo, hi)
            closed = [t for t in cl if s <= t.entry_idx <= e and t.status == "closed"]
            pf = portfolio(cl, close, code_ix, dates, s, e)
            res = pf.pop("_res")
            o[pname] = {"trades": trade_stats(closed), "pf": pf}
            if pname == "full":
                o["_res"] = res
        out[acc] = o
    return out


# ------------------------------------------------------------------ 시나리오
def run_rules(ctx: Ctx, start_idx: int, N: int | None, jump_on: bool):
    f2 = block_features(ctx, N if jump_on else None)
    hook = make_hook(ctx, jump_on)
    return {"A": cands_a(ctx, f2, ctx.a_x, start_idx, hook), "C": cands_c(ctx, f2, ctx.a_x, hook)}


def run_engine(ctx: Ctx, start_idx: int):
    return {"A": candidates_a(ctx.p, ctx.f, ctx.a_raw, start_idx), "C": candidates_c(ctx.p, ctx.f, ctx.a_raw)}


def panel_of(long: pd.DataFrame, codes: set, start: str | None = None) -> Panel:
    d = long[long["code"].isin(codes)]
    if start:
        d = d[d["date"] >= start]
    return build_panel(d)


def delist_analysis(ctx: Ctx, cands: dict, dlinfo: pd.DataFrame, start_idx: int, ev: dict) -> dict:
    cat = dict(zip(dlinfo["Code"], dlinfo["cat"]))
    out = {}
    rows = []
    dates = list(ctx.p.dates)
    for acc, cl in cands.items():
        cl = [t for t in cl if t.entry_idx >= start_idx and t.status == "closed"]
        on_d = [t for t in cl if t.code in cat]
        held = [t for t in on_d if t.reason == "delist"]
        o = {"all": len(cl), "on_delisted": len(on_d), "on_delisted_stats": trade_stats(on_d),
             "held_into_delist": len(held), "reasons_on_delisted": pd.Series([t.reason for t in on_d]).value_counts().to_dict()}
        r = np.array([t.ret for t in held]) if held else np.array([])
        if len(r):
            o["held_dist"] = {"mean": float(r.mean()), "median": float(np.median(r)),
                              "p10": float(np.percentile(r, 10)), "p25": float(np.percentile(r, 25)),
                              "p75": float(np.percentile(r, 75)), "p90": float(np.percentile(r, 90)),
                              "min": float(r.min()), "max": float(r.max()), "win": float(np.mean(r > 0))}
        bycat = {}
        for c in sorted(set(cat.values())):
            tc = [t for t in on_d if cat[t.code] == c]
            hc = [t for t in held if cat[t.code] == c]
            bycat[c] = {"stocks": int(sum(1 for v in cat.values() if v == c)),
                        "stocks_traded": len({t.code for t in tc}), "trades": len(tc),
                        "mean": float(np.mean([t.ret for t in tc])) if tc else None,
                        "held": len(hc), "held_mean": float(np.mean([t.ret for t in hc])) if hc else None,
                        "held_median": float(np.median([t.ret for t in hc])) if hc else None}
        o["by_cat"] = bycat
        res = ev[acc]["_res"]
        tk = [p for p in res.positions if p.trade.code in cat and p.trade.status == "closed"]
        o["portfolio_taken_on_delisted"] = len(tk)
        o["portfolio_taken_held_into_delist"] = sum(1 for p in tk if p.trade.reason == "delist")
        o["portfolio_pnl_on_delisted_pct_capital"] = float(sum(p.amount * p.trade.ret for p in tk) / K.CAPITAL)
        o["portfolio_pnl_delist_exits_pct_capital"] = float(sum(p.amount * p.trade.ret for p in tk
                                                                if p.trade.reason == "delist") / K.CAPITAL)
        # 목록 누락 50건 영향 범위(거래 단위 평균)
        bad = bycat.get(BAD, {})
        N_all = len(cl)
        tot = sum(t.ret for t in cl)
        if bad.get("stocks"):
            per = bad["trades"] / bad["stocks"]
            extra = 50 * per
            lo1 = (tot + extra * (bad["mean"] or 0)) / (N_all + extra)
            lo2 = (tot + extra * (bad["held_mean"] if bad["held_mean"] is not None else (bad["mean"] or 0))) / (N_all + extra)
            o["missing50"] = {"extra_trades": extra, "upper": tot / N_all, "lower_bad_mean": lo1, "lower_bad_held_mean": lo2}
        out[acc] = o
        for t in on_d:
            rows.append({"account": acc, "code": t.code, "cat": cat[t.code], "entry_date": dates[t.entry_idx],
                         "exit_date": dates[t.exit_idx], "reason": t.reason, "half": t.half_idx is not None,
                         "gate": t.gate, "ret": round(t.ret, 5)})
    return out, rows


def strip(ev: dict) -> dict:
    return {acc: {k: v for k, v in o.items() if not k.startswith("_")} for acc, o in ev.items()}


def adjust_merger(cands: dict, merger_codes: set, haircut: float) -> dict:
    out = {}
    for acc, cl in cands.items():
        new = []
        for t in cl:
            if t.reason == "delist" and t.code in merger_codes:
                t = copy.copy(t)
                t.exit_px = t.exit_px * (1 - haircut)
            new.append(t)
        out[acc] = new
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="r1cache")
    ap.add_argument("--out", default="research/r1_survivorship")
    args = ap.parse_args(argv)
    T0 = time.time()
    meta = {"run_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "engine_cost": K.COST}
    long, listed, dl = load_data(Path(args.cache), meta)
    dl["DelistingDate"] = pd.to_datetime(dl["DelistingDate"])
    U0 = set(listed["Code"])
    D = set(dl["Code"])
    U1 = U0 | D
    merger = set(dl.loc[dl["cat"] == MERGER, "Code"])
    have = set(long["code"].unique())
    meta.update({"n_U0": len(U0 & have), "n_D": len(D & have), "n_merger": len(merger & have)})
    meta["rule0_suspended_ohl"] = suspended_ohl(long, D)
    log(f"data ok {time.time() - T0:.0f}s U0={meta['n_U0']} D={meta['n_D']}")

    periods = {"full": (BT_START, "2099-12-31"), "2016_2021": SUB1, "2022_end": SUB2}
    R = {}

    # R0: 재현(엔진 그대로, 2015-01-01부터, 0.25%)
    ctxr = make_ctx(panel_of(long, U0, REPRO_START), set())
    s = next(i for i, d in enumerate(ctxr.p.dates) if d >= BT_START)
    cr = run_engine(ctxr, s)
    # 다시 쓴 루프 = 엔진 확인
    meta["replica_check"] = {"A": same_trades(cr["A"], cands_a(ctxr, ctxr.f, ctxr.a_raw, s)),
                             "C": same_trades(cr["C"], cands_c(ctxr, ctxr.f, ctxr.a_raw))}
    R["R0"] = strip(evaluate(ctxr, cr, 0.0025, periods))
    meta["repro_window"] = [ctxr.p.dates[0], ctxr.p.dates[s], ctxr.p.dates[-1]]
    del ctxr, cr
    log(f"R0 done {time.time() - T0:.0f}s replica={meta['replica_check']}")

    for u, codes in [("0", U0), ("1", U1), ("X", U1 - merger)]:
        c = make_ctx(panel_of(long, codes), D)
        dates = list(c.p.dates)
        s = next(i for i, d in enumerate(dates) if d >= BT_START)
        if u == "X":
            R["X1"] = strip(evaluate(c, run_rules(c, s, 60, True), 0.0045, periods))
            del c
            continue
        meta["bt_window"] = [dates[0], dates[s], dates[-1]]
        meta[f"jump_events_U{u}"] = int(sum(len(e) for e in c.events))
        meta[f"jump_events_U{u}_after2016"] = int(sum(int((np.array(dates)[e] >= BT_START).sum())
                                                      for e in c.events if len(e)))
        if u == "1":
            jl = []
            for j, ev in enumerate(c.events):
                for e in ev:
                    if dates[e] >= "2015-01-01":
                        prev = c.p.close.iloc[:e, j].dropna()
                        jl.append({"code": c.p.codes[j], "date": dates[e], "delisted": bool(c.delisted[j]),
                                   "ret": round(float(c.p.close.iloc[e, j] / prev.iloc[-1] - 1), 4) if len(prev) else None})
            meta["jump_event_list_U1"] = jl
        R[f"E{u}"] = strip(evaluate(c, run_engine(c, s), 0.0045, periods))
        mc = run_rules(c, s, 60, True)
        ev = evaluate(c, mc, 0.0045, periods)
        if u == "1":
            da, rows = delist_analysis(c, mc, dl, s, ev)
            R["delist"] = da
            for h in [0.05, 0.10]:
                R[f"G1_{int(h * 100)}"] = strip(evaluate(c, adjust_merger(mc, merger, h), 0.0045, periods))
        R[f"M{u}"] = strip(ev)
        R[f"M{u}"]["_reasons"] = {acc: pd.Series([t.reason for t in cl if t.entry_idx >= s and t.status == "closed"])
                                  .value_counts().to_dict() for acc, cl in mc.items()}
        for tag, N, on in [("off", None, False), ("20", 20, True), ("120", 120, True)]:
            R[f"J{u}_{tag}"] = strip(evaluate(c, run_rules(c, s, N, on), 0.0045, periods))
        del c, mc, ev
        log(f"U{u} done {time.time() - T0:.0f}s")
    K.COST = meta["engine_cost"]
    meta["elapsed_sec"] = round(time.time() - T0)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps({"meta": meta, "results": R}, ensure_ascii=False, indent=1,
                                                 default=str))
    pd.DataFrame(rows).to_csv(out / "delisted_trades.csv", index=False)
    (out / "results.md").write_text(render(meta, R))
    emit_notices(meta, R)
    Path("notices.txt").write_text("\n".join(NOTICES) + "\n")
    print("\n".join(NOTICES))
    return 0


# ------------------------------------------------------------------ 출력
def pc(x, d=2, sign=True):
    if x is None:
        return "-"
    return f"{x * 100:+.{d}f}%" if sign else f"{x * 100:.{d}f}%"


def row(name, v):
    t, p = v["trades"], v["pf"]
    if t.get("n", 0) == 0:
        return f"| {name} | 0 | | | | | | |"
    return (f"| {name} | {t['n']} | {pc(t['win'], 1, False)} | {pc(t['mean'])} | {pc(t['expectancy'])} | "
            f"{pc(t['gate_mean'])} | {pc(p['cagr'], 1, False)} | {pc(p['mdd'], 1, False)} | {p['entries']} |")


def render(meta, R) -> str:
    L = ["# R1 생존편향 재시험 — 실행 결과(자동 생성)", "",
         f"- 기간: {meta['bt_window']}, 재현 창 {meta['repro_window']}",
         f"- 종목: U0 {meta['n_U0']} / 상장폐지 {meta['n_D']}(합병·주식교환 {meta['n_merger']})",
         f"- 다시 쓴 루프 = 엔진: {meta['replica_check']}",
         f"- 급변 사건: U0 {meta['jump_events_U0']}(2016~ {meta['jump_events_U0_after2016']}), "
         f"U1 {meta['jump_events_U1']}(2016~ {meta['jump_events_U1_after2016']})",
         f"- 거래정지 행 O/H/L: {json.dumps(meta['rule0_suspended_ohl'], ensure_ascii=False)}", ""]
    hdr = ["| 시나리오 | 거래 수 | 승률 | 거래당 평균 | 기대값 | 게이트 열림 평균 | CAGR | MDD | 진입 |",
           "|---|---|---|---|---|---|---|---|---|"]
    for acc in ["A", "C"]:
        for per in ["full", "2016_2021", "2022_end"]:
            L += [f"## {acc} — {per}", ""] + hdr
            for name, v in R.items():
                if isinstance(v, dict) and acc in v and per in v[acc]:
                    L.append(row(name, v[acc][per]))
            L.append("")
    L += ["## 상장폐지 거래", "", "```", json.dumps(R["delist"], ensure_ascii=False, indent=1), "```"]
    return "\n".join(L)


def emit_notices(meta, R):
    for acc in ["A", "C"]:
        for per in ["full", "2016_2021", "2022_end"]:
            parts = []
            for name in ["R0", "E0", "E1", "M0", "M1"]:
                v = R[name][acc][per]
                t, p = v["trades"], v["pf"]
                parts.append(f"{name} n{t['n']} w{t['win'] * 100:.1f} m{t['mean'] * 100:+.2f} "
                             f"g{(t['gate_mean'] or 0) * 100:+.2f} cagr{p['cagr'] * 100:.1f} mdd{p['mdd'] * 100:.1f} e{p['entries']}")
            notice(f"{acc}-{per}", " | ".join(parts))
    for acc in ["A", "C"]:
        parts = []
        for name in ["J0_off", "J1_off", "J0_20", "J1_20", "J0_120", "J1_120", "X1", "G1_5", "G1_10"]:
            v = R[name][acc]["full"]
            parts.append(f"{name} n{v['trades']['n']} m{v['trades']['mean'] * 100:+.2f} "
                         f"cagr{v['pf']['cagr'] * 100:.1f} mdd{v['pf']['mdd'] * 100:.1f}")
        notice(f"sens-{acc}", " | ".join(parts))
    for acc in ["A", "C"]:
        d = R["delist"][acc]
        hd = d.get("held_dist", {})
        notice(f"delist-{acc}", f"all {d['all']} onD {d['on_delisted']} m{d['on_delisted_stats'].get('mean', 0) * 100:+.2f} "
                                f"held {d['held_into_delist']} held_mean {hd.get('mean', 0) * 100:+.1f} med {hd.get('median', 0) * 100:+.1f} "
                                f"p10 {hd.get('p10', 0) * 100:+.1f} pf_taken {d['portfolio_taken_on_delisted']} "
                                f"pf_delist {d['portfolio_taken_held_into_delist']} pnl {d['portfolio_pnl_on_delisted_pct_capital'] * 100:+.1f}% "
                                f"miss50 {json.dumps({k: (round(v, 1) if k == 'extra_trades' else round(v * 100, 3)) for k, v in d.get('missing50', {}).items()})}")
    o = meta["rule0_suspended_ohl"]
    notice("data", f"U0 {meta['n_U0']} D {meta['n_D']} merger {meta['n_merger']} replica {meta['replica_check']} "
                   f"jumps U0 {meta['jump_events_U0_after2016']} U1 {meta['jump_events_U1_after2016']} "
                   f"cache {meta['data_from_cache']} window {meta['bt_window']} elapsed {meta['elapsed_sec']}s")
    notice("rule0", json.dumps(o, ensure_ascii=False)[:900])
    notice("list", f"src {meta.get('delisting_source')} rows {meta.get('delisting_rows')} common {meta.get('delisted_common')} "
                   f"used {meta.get('delisted_used')} also_listed {len(meta.get('delisted_also_listed_now', []))} "
                   f"trunc {len(meta.get('delisted_truncated', []))} gap {meta.get('delist_gap_days')} "
                   f"fail {len(meta.get('fetch_failed', {}))} empty {len(meta.get('fetch_empty', []))} "
                   f"mk {meta.get('delisting_market_values')} cat {meta.get('delisted_by_cat')}")


if __name__ == "__main__":
    sys.exit(main())
