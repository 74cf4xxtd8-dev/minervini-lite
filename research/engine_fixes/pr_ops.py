"""PR 전후 비교(운영 배치 재현). compare.py fetch-ops가 만든 ops.pkl을 쓴다. 저장소의 ledger/는 읽기만 한다.

    run    : 한 엔진으로 두 경우를 돌린다 → pr_<이름>.json
             redo = 최신 장부 위에서 같은 날을 다시 계산(--force), next = 직전 장부에서 그날을 정규 처리
    report : 지금 엔진(main)과 PR 엔진, 저장소 기록을 비교 → pr_results.md
"""
import argparse
import datetime as dt
import json
import shutil
import sys
import tempfile
from pathlib import Path

ap = argparse.ArgumentParser()
ap.add_argument("stage", choices=["run", "report"])
ap.add_argument("--engine")
ap.add_argument("--name", choices=["main", "pr"])
ap.add_argument("--cache", default="efcache")
ap.add_argument("--ledger", help="최신 장부")
ap.add_argument("--prev", help="직전 거래일 장부")
ap.add_argument("--out", default="efout")
a = ap.parse_args()
OUT = Path(a.out)
OUT.mkdir(parents=True, exist_ok=True)
FILES = ["A/trades.csv", "A/nav.csv", "C/trades.csv", "C/nav.csv", "c_orders_next.csv"]


def run():
    sys.path.insert(0, a.engine)
    import pandas as pd
    from minervini import daily
    from minervini.collect import FetchResult
    D = pd.read_pickle(Path(a.cache) / "ops.pkl")

    def many(cs, start, end=None, **kw):
        r = FetchResult()
        for c in cs:
            if c in D["frames"]:
                r.frames[c] = D["frames"][c]
            else:
                r.failed[c] = "none"
        return r

    def no(*x, **k):
        raise ConnectionError("비교에 쓰지 않음")
    now = dt.datetime.fromisoformat(D["asof"] + "T21:00").replace(tzinfo=daily.KST)
    res = {"asof": D["asof"], "committed": {n: (Path(a.ledger) / n).read_text() for n in FILES}}
    for case, src, force in (("redo", a.ledger, True), ("next", a.prev, False)):
        with tempfile.TemporaryDirectory() as t:
            L = Path(t) / "ledger"
            shutil.copytree(src, L)
            before = (L / "last_date.txt").read_text().strip()
            o = daily.run(L, Path(t) / "s", force, now, None, fetch_listing=lambda: D["listing"].copy(), fetch_index=no,
                          fetch_many=many, fetch_sectors=no)
            u = L / "universe.csv"
            r = {"from": before, "status": o["status"], "message": o.get("message")}
            if o["status"] == "processed":
                r |= {"as_of": o["as_of"], "warnings": o["ctx"]["warnings"], "universe": o["ctx"]["universe"],
                      "files": {n: (L / n).read_text() for n in FILES}}
                again = daily.run(L, Path(t) / "s", False, now, None, fetch_listing=lambda: D["listing"].copy(), fetch_index=no,
                                  fetch_many=many, fetch_sectors=no)
                r["again"] = again["status"]
            if u.exists():
                d = pd.read_csv(u, dtype=str, keep_default_na=False)
                r["universe_csv"] = {"rows": len(d), "left": int((d["left_after"] != "").sum()), "gaps": int((d["gaps"] != "").sum())}
            res[case] = r
    (OUT / f"pr_{a.name}.json").write_text(json.dumps(res, ensure_ascii=False))
    print(a.name, {c: {k: v for k, v in res[c].items() if k != "files"} for c in ("redo", "next")})


def report():
    M, P = (json.loads((OUT / f"pr_{n}.json").read_text()) for n in ("main", "pr"))
    L = [f"# PR 전후 비교 (기준일 {M['asof']}, 자동 생성)", ""]
    for case, title in (("redo", "최신 장부 위에서 같은 날 다시 계산"), ("next", "직전 장부에서 그날을 정규 처리")):
        m, p = M[case], P[case]
        L += [f"## {title}", "", f"- 상태: main {m['status']}, PR {p['status']} (시작 장부 {p['from']})",
              f"- 바로 다시 돌리면: main {m.get('again')}, PR {p.get('again')}",
              f"- 대상 종목: main {m.get('universe')}, PR {p.get('universe')} · PR의 universe.csv: {p.get('universe_csv')}",
              f"- 경고: main {m.get('warnings')}, PR {p.get('warnings')}", "",
              "| 파일 | main = 저장소 기록 | PR = main | PR = 저장소 기록 |", "|---|---|---|---|"]
        if "files" in m and "files" in p:
            y = lambda b: "같음" if b else "**다름**"
            for n in FILES:
                L.append(f"| {n} | {y(m['files'][n] == M['committed'][n])} | {y(p['files'][n] == m['files'][n])} | {y(p['files'][n] == M['committed'][n])} |")
        L.append("")
    (OUT / "pr_results.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))


{"run": run, "report": report}[a.stage]()
