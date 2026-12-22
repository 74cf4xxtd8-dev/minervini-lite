"""애프터마켓 마감(20:00 KST) 무렵 오늘 일봉이 언제 최종값이 되는지 잰다. 운영과 같은 경로(collect.stock_daily), 읽기 전용."""
import datetime as dt
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from minervini import collect  # noqa: E402
from minervini.universe import common_stocks  # noqa: E402

KST = dt.timezone(dt.timedelta(hours=9))
TIMES = ["19:50", "19:58", "20:01", "20:03", "20:05", "20:08", "20:12", "20:20", "20:30", "20:41"]
now = lambda: dt.datetime.now(KST)
today = now().strftime("%Y-%m-%d")
lst = collect.listing()
cs = common_stocks(lst)["Code"].tolist()
if "Amount" in lst.columns:              # 거래대금 상위 30 + 전체에서 고르게 30
    top = lst.assign(Code=lst["Code"].astype(str).str.zfill(6)).sort_values("Amount", ascending=False)["Code"]
    top = [c for c in top if c in set(cs)][:30]
else:
    top = cs[:30]
rest = [c for c in cs if c not in set(top)]
codes = top + rest[:: max(1, len(rest) // 30)][:30]
start = (now() - dt.timedelta(days=10)).strftime("%Y-%m-%d")
snaps = []
for t in TIMES:
    h, m = map(int, t.split(":"))
    target = now().replace(hour=h, minute=m, second=0, microsecond=0)
    wait = (target - now()).total_seconds()
    if wait < -60:
        continue                         # 이미 지난 시각은 건너뛴다
    time.sleep(max(0, wait))
    began = now().strftime("%H:%M:%S")
    r = collect.fetch_many(codes, start)
    row = {}
    for c, f in r.frames.items():
        if len(f) and str(f.index[-1])[:10] == today:
            row[c] = [float(x) for x in f.iloc[-1]]
    snaps.append({"target": t, "began": began, "ended": now().strftime("%H:%M:%S"), "rows": row, "failed": len(r.failed)})
    print(t, began, len(row), len(r.failed), flush=True)
last = snaps[-1]["rows"]
L = [f"# 오늘 일봉이 최종값이 되는 시각 ({today}, {len(codes)}종목, 기준 = 마지막 측정 {snaps[-1]['began']} KST)", "",
     "| 측정(KST) | 종목 | 거래량이 최종과 다름 | 종가가 최종과 다름 | 고가·저가가 다름 | 거래량/최종 최솟값 | 실패 |", "|---|---|---|---|---|---|---|"]
out = []
for s in snaps:
    k = [c for c in s["rows"] if c in last]
    d = {"began": s["began"], "ended": s["ended"], "n": len(k), "vol_diff": sum(s["rows"][c][4] != last[c][4] for c in k),
         "close_diff": sum(s["rows"][c][3] != last[c][3] for c in k), "hl_diff": sum(s["rows"][c][1:3] != last[c][1:3] for c in k),
         "min_vol_ratio": min((s["rows"][c][4] / last[c][4] for c in k if last[c][4] > 0), default=None), "failed": s["failed"]}
    out.append(d)
    L.append(f"| {d['began']} | {d['n']} | {d['vol_diff']} | {d['close_diff']} | {d['hl_diff']} | {d['min_vol_ratio'] or 0:.4f} | {d['failed']} |")
Path(__file__).with_name("final_bar.json").write_text(json.dumps({"date": today, "codes": codes, "snaps": out}, ensure_ascii=False, indent=1))
Path(__file__).with_name("final_bar.md").write_text("\n".join(L) + "\n")
print("\n".join(L))
