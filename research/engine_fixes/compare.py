"""엔진 수정안(patches/) 전후 비교. 연구 전용: 저장소의 minervini/ 와 ledger/ 는 바꾸지 않는다.

엔진은 --engine 폴더에서 import한다(수정안을 적용한 사본 또는 원본). 단계:
    fetch-bt  : 네이버 siseJson 일봉 2014~ (현재 상장 + 2016년 이후 상장폐지) → cache
    fetch-ops : 운영과 같은 경로(collect.fetch_many, FDR) DATA_START~END → cache
    bt        : 한 엔진·한 유니버스의 백테스트 → bt_<variant>_<universe>.json
    ops       : 운영 배치 daily.run을 임시 폴더에 재현 → ops_<variant>.json
    report    : 결과 모으기 → results.json, results.md
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("stage", choices=["fetch-bt", "fetch-ops", "bt", "ops", "report"])
ap.add_argument("--engine", default=str(Path(__file__).resolve().parents[2]))
ap.add_argument("--variant", default="base")
ap.add_argument("--universe", default="listed", choices=["listed", "with_delisted"])
ap.add_argument("--cache", default="efcache")
ap.add_argument("--out", default="efout")
ap.add_argument("--ledger", default=str(Path(__file__).resolve().parents[2] / "ledger"))
args = ap.parse_args()
sys.path.insert(0, args.engine)

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from minervini import collect, config as K  # noqa: E402
from minervini.universe import CODE_RE, MARKETS, common_stocks  # noqa: E402

CACHE, OUT = Path(args.cache), Path(args.out)
CACHE.mkdir(exist_ok=True, parents=True)
OUT.mkdir(exist_ok=True, parents=True)
END = "2026-12-21"                       # 백테스트 끝 날짜(고정). 모의 장부 비교는 --ledger의 last_date.txt 날짜를 쓴다
LEDGER_FILES = ["A/trades.csv", "A/nav.csv", "C/trades.csv", "C/nav.csv", "c_orders_next.csv"]
PERIODS = {"2016~2026": ("2016-01-01", END), "2016~2021": ("2016-01-01", "2021-12-31"), "2022~2026": ("2022-01-01", END)}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}


def wide_codes(df):
    """이름 거름 전 후보: 시장·코드 규칙만 적용하고 스팩 꼴만 뺀다. 이름 거름은 엔진별 common_stocks가 한다."""
    d = df[["Code", "Name", "Market"]].copy()
    d["Code"] = d["Code"].astype(str).str.zfill(6)
    d["Name"] = d["Name"].astype(str)
    return d[d["Market"].isin(MARKETS) & d["Code"].str.match(CODE_RE) & ~d["Name"].str.contains(r"스팩(?:\s?\d+호)?$")].drop_duplicates("Code")


def sisejson(code):
    import requests
    url = (f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1&startTime=20140101"
           f"&endTime={END.replace('-', '')}&timeframe=day")
    last = None
    for k in range(3):
        try:
            r = requests.get(url, headers=UA, timeout=30)
            r.raise_for_status()
            rows = re.findall(r'\["(\d{8})",\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)', r.text)
            df = pd.DataFrame(rows, columns=["Date"] + collect.PRICE_COLS)
            df["Date"] = pd.to_datetime(df["Date"], format="%Y%m%d")
            return df.set_index("Date").astype(float).sort_index()
        except Exception as e:
            last = e
            time.sleep(1 + k)
    raise RuntimeError(f"{code}: {last}")


def fetch_bt():
    listed = wide_codes(collect.listing())
    try:
        import FinanceDataReader as fdr
        d = fdr.StockListing("KRX-DELISTING")
    except Exception:
        d = collect.cached_listing("delisting", days_back=60)
    d = d.rename(columns={"Symbol": "Code"})
    d["DelistingDate"] = pd.to_datetime(d["DelistingDate"], errors="coerce")
    d = d[d["DelistingDate"] >= "2016-01-01"]
    dl = wide_codes(d)
    dl = dl[~dl["Code"].isin(set(listed["Code"]))]
    last_day = d.drop_duplicates("Code", keep="last").assign(Code=lambda x: x["Code"].astype(str).str.zfill(6)).set_index("Code")["DelistingDate"]
    codes = sorted(set(listed["Code"]) | set(dl["Code"]))
    frames, failed = {}, {}

    def one(c):
        try:
            return c, sisejson(c), None
        except Exception as e:
            return c, None, str(e)[:100]
    with ThreadPoolExecutor(6) as ex:
        for c, f, err in ex.map(one, codes):
            if err:
                failed[c] = err
            elif len(f):
                frames[c] = f
    for c in dl["Code"]:                 # 코드 재사용 의심: 폐지일 뒤 행 버림
        if c in frames:
            frames[c] = frames[c][frames[c].index <= last_day[c] + pd.Timedelta(days=10)]
    pd.to_pickle({"listed": listed, "delisted": dl, "long": collect.to_long(frames), "failed": failed}, CACHE / "bt.pkl")
    print("fetch-bt", len(codes), "failed", len(failed))
    if len(failed) > 0.01 * len(codes):
        raise SystemExit("수집 실패 1% 초과")


def fetch_ops():
    lst = collect.listing()
    led = Path(args.ledger)
    asof = (led / "last_date.txt").read_text().strip()
    committed = {n: (led / n).read_text() for n in LEDGER_FILES}
    r = collect.fetch_many(sorted(wide_codes(lst)["Code"]), K.DATA_START, asof)
    if len(r.failed) > 0.01 * len(r.frames):
        raise SystemExit(f"수집 실패 {len(r.failed)}")
    frames = {c: f[[str(x)[:10] <= asof for x in f.index]] for c, f in r.frames.items()}
    pd.to_pickle({"listing": lst[["Code", "Name", "Market"]], "frames": frames, "failed": r.failed,
                  "asof": asof, "committed": committed}, CACHE / "ops.pkl")
    print("fetch-ops", asof, len(frames), "failed", r.failed)


def bt():
    from minervini.daily import build_panel
    from minervini.indicators import compute
    from minervini.portfolio import max_drawdown, nav_series, replay
    from minervini.trades import arrays, candidates_a, candidates_c
    D = pd.read_pickle(CACHE / "bt.pkl")
    listed = common_stocks(D["listed"])
    uni = set(listed["Code"])
    delisted = set()
    if args.universe == "with_delisted":
        delisted = set(common_stocks(D["delisted"])["Code"])
        uni |= delisted
    long = D["long"]
    p = build_panel(long[long["code"].isin(uni)])
    f = compute(p)
    a = arrays(p, f)
    dates, codes = list(p.dates), list(p.codes)
    ix = {c: k for k, c in enumerate(codes)}
    vol, close = p.volume.values, f.close.values
    s0 = next(i for i, d in enumerate(dates) if d >= "2016-01-01")
    cands = {"A": candidates_a(p, f, a, s0), "C": candidates_c(p, f, a)}
    # 상장폐지로 데이터가 끝난 열린 거래는 마지막 거래일 종가로 끝낸다(엔진 밖 처리, 모든 변형에 똑같이)
    traded = (vol > 0) & ~np.isnan(close)
    for cl in cands.values():
        for t in cl:
            if t.status == "open" and t.code in delisted:
                j = ix[t.code]
                q = int(np.where(traded[:, j])[0][-1])
                if q < len(dates) - 1:
                    q = max(q, t.entry_idx)
                    t.status, t.exit_idx, t.exit_px, t.reason = "closed", q, float(close[q, j]), "delist"
    res = {"variant": args.variant, "universe": args.universe, "n_codes": len(codes), "window": [dates[s0], dates[-1]],
           "gate_open_days": int(f.gate_open.iloc[s0:].sum()), "days": len(dates) - s0,
           "gate": [bool(x) for x in f.gate_open.iloc[s0:]], "acc": {}}
    for acc, cl in cands.items():
        cl = [t for t in cl if t.entry_idx >= s0]
        o = {"periods": {}}
        for name, (lo, hi) in PERIODS.items():
            s = next(i for i, d in enumerate(dates) if d >= lo)
            e = max(i for i, d in enumerate(dates) if d <= hi)
            r = np.array([t.ret for t in cl if s <= t.entry_idx <= e and t.status == "closed"])
            g = np.array([t.ret for t in cl if s <= t.entry_idx <= e and t.status == "closed" and t.gate])
            rp = replay([t for t in cl if t.entry_idx <= e], s)
            nav = [x["nav"] for x in nav_series(rp, close, ix, s, e + 1)]
            o["periods"][name] = {"n": len(r), "win": float((r > 0).mean()), "mean": float(r.mean()), "gate_n": len(g),
                                  "gate_mean": float(g.mean()), "entries": len(rp.positions),
                                  "cagr": float((nav[-1] / K.CAPITAL) ** (252 / (e + 1 - s)) - 1), "mdd": float(max_drawdown(nav))}
            if name == "2016~2026":
                o["taken"] = [[x.trade.code, dates[x.trade.entry_idx]] for x in rp.positions]
        o["halt_exits"] = sum(1 for t in cl if t.status == "closed" and not vol[t.exit_idx, ix[t.code]] > 0)
        o["trades"] = [[t.code, dates[t.entry_idx], dates[t.exit_idx] if t.status == "closed" else None,
                        round(float(t.exit_px), 4) if t.status == "closed" else None, t.reason,
                        round(float(t.ret), 6) if t.status == "closed" else None, bool(t.gate),
                        bool(t.status == "closed" and not vol[t.exit_idx, ix[t.code]] > 0)] for t in cl]
        res["acc"][acc] = o
    (OUT / f"bt_{args.variant}_{args.universe}.json").write_text(json.dumps(res, ensure_ascii=False))
    print(args.variant, args.universe, {k: v["periods"] for k, v in res["acc"].items()})


def ops():
    from minervini import daily
    from minervini.collect import FetchResult
    D = pd.read_pickle(CACHE / "ops.pkl")

    def many(cs, start, end=None, **kw):
        r = FetchResult()
        for c in cs:
            if c in D["frames"]:
                r.frames[c] = D["frames"][c]
            else:
                r.failed[c] = "none"
        return r

    def no(*a, **k):
        raise ConnectionError("비교에 쓰지 않음")
    now = dt.datetime.fromisoformat(D["asof"] + "T21:00").replace(tzinfo=daily.KST)
    with tempfile.TemporaryDirectory() as t:
        for n, txt in D["committed"].items():        # 운영처럼 직전 장부가 있는 상태에서 다시 계산한다
            (Path(t) / "l" / n).parent.mkdir(parents=True, exist_ok=True)
            (Path(t) / "l" / n).write_text(txt, encoding="utf-8")
        (Path(t) / "l" / "last_date.txt").write_text(D["asof"] + "\n")
        o = daily.run(Path(t) / "l", Path(t) / "s", True, now, None, fetch_listing=lambda: D["listing"], fetch_index=no,
                      fetch_many=many, fetch_sectors=no)
        assert o["status"] == "processed" and o["as_of"] == D["asof"], o
        L = Path(t) / "l"
        res = {"variant": args.variant, "asof": D["asof"], "warnings": o["ctx"]["warnings"], "universe": o["ctx"]["universe"], "gate_history": o["ctx"]["gate_history"],
               "a_signals": [[s["code"], s["name"], s["skip"]] for s in o["ctx"]["a_signals"]],
               "files": {n: (L / n).read_text() for n in LEDGER_FILES}}
    committed = D["committed"]
    res["same_as_committed"] = {n: res["files"][n] == committed[n] for n in committed}
    if args.variant == "base":
        res["committed"] = committed
    (OUT / f"ops_{args.variant}.json").write_text(json.dumps(res, ensure_ascii=False))
    print(args.variant, res["universe"], res["same_as_committed"])


NAMES = {"base": "지금 엔진", "halt": "① 거래정지일", "name": "② 이름 거름", "all": "모두 적용"}


def report():
    B = {}
    for fp in OUT.glob("bt_*.json"):
        r = json.loads(fp.read_text())
        B[r["universe"], r["variant"]] = r
    O = {v: json.loads((OUT / f"ops_{v}.json").read_text()) for v in NAMES if (OUT / f"ops_{v}.json").exists()}
    pc = lambda x, d=2: f"{x * 100:+.{d}f}%"
    L = ["# 엔진 수정 전후 비교 (자동 생성)", ""]
    S = {"bt": {}, "diff": {}, "ops": {}}
    for u in ["listed", "with_delisted"]:
        if (u, "base") not in B:
            continue
        b = B[u, "base"]
        L += [f"## 백테스트 — {'현재 상장 종목' if u == 'listed' else '상장폐지 포함'} ({b['window'][0]}~{b['window'][1]}, 비용 {K.COST * 100:.2f}%)", ""]
        for v in NAMES:
            if (u, v) in B:
                L.append(f"- {NAMES[v]}: 종목 {B[u, v]['n_codes']}, 게이트 열린 날 {B[u, v]['gate_open_days']}/{B[u, v]['days']}, "
                         f"지금 엔진과 게이트가 다른 날 {sum(x != y for x, y in zip(b['gate'], B[u, v]['gate']))}")
        L.append("")
        for acc in "AC":
            L += [f"### {acc} 계좌", "", "| 엔진 | 구간 | 거래 | 승률 | 거래당 평균 | 게이트 열림 평균 | CAGR | MDD | 진입 | 정지일 청산 |", "|---|---|---|---|---|---|---|---|---|---|"]
            for per in PERIODS:
                for v in NAMES:
                    if (u, v) not in B:
                        continue
                    o = B[u, v]["acc"][acc]
                    x = o["periods"][per]
                    S["bt"][f"{u}|{v}|{acc}|{per}"] = {**x, "halt_exits": o["halt_exits"]}
                    L.append(f"| {NAMES[v]} | {per} | {x['n']:,} | {x['win'] * 100:.1f}% | {pc(x['mean'])} | {pc(x['gate_mean'])} | "
                             f"{pc(x['cagr'], 1)} | {pc(x['mdd'], 1)} | {x['entries']} | {o['halt_exits'] if per == '2016~2026' else ''} |")
            L.append("")
            base = {(t[0], t[1]): t for t in b["acc"][acc]["trades"]}
            for v in ["halt", "name", "all"]:
                if (u, v) not in B:
                    continue
                o = B[u, v]["acc"][acc]
                new = {(t[0], t[1]): t for t in o["trades"]}
                ch = [k for k in base.keys() & new.keys() if base[k][2:6] != new[k][2:6]]
                cc = [k for k in ch if base[k][5] is not None and new[k][5] is not None]
                hx = [k for k in cc if base[k][7]]
                tb, tn = {tuple(t) for t in b["acc"][acc]["taken"]}, {tuple(t) for t in o["taken"]}
                m = lambda ks, d: float(np.mean([d[k][5] for k in ks])) if ks else None
                q = {"changed": len(ch), "changed_closed": len(cc), "before_mean": m(cc, base), "after_mean": m(cc, new),
                     "halt_exit_before_n": len(hx), "halt_exit_before_mean": m(hx, base), "halt_exit_after_mean": m(hx, new),
                     "halt_exit_after_median": float(np.median([new[k][5] for k in hx])) if hx else None,
                     "only_base": len(base.keys() - new.keys()), "only_new": len(new.keys() - base.keys()),
                     "taken_common": len(tb & tn), "taken_only_base": len(tb - tn), "taken_only_new": len(tn - tb)}
                S["diff"][f"{u}|{v}|{acc}"] = q
                L.append(f"- {NAMES[v]}: {json.dumps(q, ensure_ascii=False)}")
            L.append("")
    L += ["## 모의 장부 재현 (기준일 " + (O["base"]["asof"] if "base" in O else "-") + ", 임시 폴더)", ""]
    for v, o in O.items():
        gd = [x["date"] for x, y in zip(o["gate_history"], O["base"]["gate_history"]) if x["open"] != y["open"]]
        same = {n: o["files"][n] == O["base"]["files"][n] for n in o["files"]}
        S["ops"][v] = {"universe": o["universe"], "same_as_committed": o["same_as_committed"], "same_as_base": same, "gate_diff_days": gd, "warnings": o["warnings"],
                       "gate_latest": o["gate_history"][0]}
        L.append(f"- {NAMES[v]}: {json.dumps(S['ops'][v], ensure_ascii=False)}")
        for n, okay in {**same}.items():
            if not okay:
                L += ["", f"  {n} (지금 엔진 → 수정)", "```", O["base"]["files"][n], "---", o["files"][n], "```"]
    if "base" in O:
        for n, okay in O["base"]["same_as_committed"].items():
            if not okay:
                L += ["", f"  {n} (저장소 기록 → 지금 엔진 재현)", "```", O["base"]["committed"][n], "---", O["base"]["files"][n], "```"]
    (OUT / "results.json").write_text(json.dumps(S, ensure_ascii=False, indent=1))
    (OUT / "results.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


{"fetch-bt": fetch_bt, "fetch-ops": fetch_ops, "bt": bt, "ops": ops, "report": report}[args.stage]()
