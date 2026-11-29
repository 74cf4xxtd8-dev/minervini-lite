"""C1 접속 시험: GitHub Actions에서 데이터가 받아지는지, 얼마나 걸리는지 잰다.

사용:
    python -m minervini.probe                # 표본 시험
    python -m minervini.probe --seed out.csv.gz   # 표본 시험 + 전 종목 2년 일봉 씨앗 저장

결과는 probe_result.json 과 (Actions에서) 실행 요약 화면에 남는다.
공개 데이터만 읽는다. 키·토큰을 쓰지 않는다.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta

from minervini import collect
from minervini.universe import common_stocks

SAMPLE_N = 60


def run(seed_path: str | None) -> dict:
    out: dict = {"started": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "steps": {}}
    start2y = (date.today() - timedelta(days=760)).isoformat()

    # 1) 상장목록
    t = time.time()
    try:
        lst = collect.listing()
        cs = common_stocks(lst)
        out["steps"]["listing"] = {"ok": True, "rows": int(len(lst)), "common": int(len(cs)),
                                   "columns": list(map(str, lst.columns)), "sec": round(time.time() - t, 1)}
    except Exception as e:
        out["steps"]["listing"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
        return out

    # 2) 지수
    for sym in ["KS11", "KQ11"]:
        t = time.time()
        try:
            df = collect.index_daily(sym, start2y)
            out["steps"][f"index_{sym}"] = {"ok": len(df) > 0, "rows": int(len(df)),
                                            "last": str(df.index[-1].date()) if len(df) else None,
                                            "sec": round(time.time() - t, 1)}
        except Exception as e:
            out["steps"][f"index_{sym}"] = {"ok": False, "error": f"{type(e).__name__}: {e}"}

    # 3) 종목 일봉 표본 (네이버)
    codes = cs["Code"].tolist()
    step = max(1, len(codes) // SAMPLE_N)
    sample = sorted(set(codes[::step][:SAMPLE_N]) | {"005930"})
    r = collect.fetch_many(sample, start2y, workers=4)
    rows = [len(v) for v in r.frames.values()]
    last_dates = sorted({str(v.index[-1].date()) for v in r.frames.values() if len(v)})
    per = r.seconds / max(1, len(sample))
    out["steps"]["daily_sample"] = {
        "ok": len(r.frames) > 0 and len(r.failed) <= len(sample) * 0.05,
        "requested": len(sample), "got": len(r.frames), "failed": len(r.failed),
        "failed_examples": dict(list(r.failed.items())[:5]),
        "median_rows": int(sorted(rows)[len(rows) // 2]) if rows else 0,
        "last_dates": last_dates[-3:], "sec": round(r.seconds, 1),
        "est_full_min": round(per * len(codes) / 60, 1),
    }

    # 4) 전 종목 2년 씨앗 (선택)
    if seed_path and out["steps"]["daily_sample"]["ok"]:
        r = collect.fetch_many(codes, start2y, workers=4)
        long = collect.to_long(r.frames)
        long.to_csv(seed_path, index=False, compression="gzip")
        out["steps"]["seed"] = {"ok": len(r.failed) <= len(codes) * 0.02, "codes": len(codes),
                                "got": len(r.frames), "failed": len(r.failed),
                                "failed_examples": dict(list(r.failed.items())[:10]),
                                "rows": int(len(long)), "bytes": os.path.getsize(seed_path),
                                "min": round(r.seconds / 60, 1)}
    out["finished"] = time.strftime("%Y-%m-%d %H:%M:%S %Z")
    return out


def summary_md(res: dict) -> str:
    lines = ["# C1 접속 시험 결과", "", f"시작 {res.get('started')} · 끝 {res.get('finished', '-')}", "",
             "| 단계 | 결과 | 내용 |", "|---|---|---|"]
    for k, v in res["steps"].items():
        mark = "✅" if v.get("ok") else "❌"
        detail = {kk: vv for kk, vv in v.items() if kk not in ("ok", "columns")}
        lines.append(f"| {k} | {mark} | `{json.dumps(detail, ensure_ascii=False)[:400]}` |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", default=None, help="전 종목 2년 일봉을 저장할 경로(.csv.gz)")
    ap.add_argument("--out", default="probe_result.json")
    a = ap.parse_args(argv)
    res = run(a.seed)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    md = summary_md(res)
    print(md)
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s:
        with open(s, "a", encoding="utf-8") as f:
            f.write(md)
    ok = all(v.get("ok") for v in res["steps"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
