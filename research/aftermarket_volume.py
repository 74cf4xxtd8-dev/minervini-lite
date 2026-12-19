"""애프터마켓 거래량 합산 여부 확인 (읽기 전용, 공개 시세만).

질문: 배치가 쓰는 네이버 일봉(FDR) 거래량에 16~20시 애프터마켓(KRX)·NXT 거래가 들어가는가?
방법: 같은 종목·같은 날의
  (1) FDR 일봉 거래량(배치와 같은 경로)
  (2) 네이버 분봉 거래량을 시간대별로 나눈 합(09:00~15:30 / 15:30~16:00 / 16:00~20:00)
을 비교한다. 분봉 형식을 모르면 원문 앞부분을 그대로 남긴다.
결과: aftermarket_result.json + 실행 요약.
"""
from __future__ import annotations

import json
import os
import re
import sys
import traceback

import requests

CODES = ["005930", "000660", "035420", "005380", "068270",   # 코스피 대형
         "247540", "086520", "196170", "028300", "263750",   # 코스닥 대형
         "042700", "012450", "010140", "064350", "039030"]   # 거래 많은 중형
UA = {"User-Agent": "Mozilla/5.0"}
out: dict = {"daily": {}, "minute": {}, "raw": {}, "errors": {}}


def fdr_daily(code: str):
    import FinanceDataReader as fdr
    df = fdr.DataReader(code, "2026-12-01")
    return {str(i)[:10]: int(v) for i, v in df["Volume"].items()}


def naver_minute(code: str):
    """fchart 분봉: <item data="YYYYMMDDHHMM|o|h|l|c|v"/> 형식(없으면 원문 저장)."""
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={code}&timeframe=minute&count=3000&requestType=0"
    t = requests.get(url, headers=UA, timeout=20).text
    rows = re.findall(r'data="([^"]+)"', t)
    if not rows:
        out["raw"][f"{code}:fchart_minute"] = t[:600]
    return rows


def naver_api_minute(code: str, day: str):
    url = (f"https://api.stock.naver.com/chart/domestic/item/{code}/minute"
           f"?startDateTime={day}0800&endDateTime={day}2100")
    r = requests.get(url, headers=UA, timeout=20)
    return r.status_code, r.text


def bucket(rows):
    """분봉 행 → 날짜별 시간대 합. 거래량 칸이 누적인지 개별인지도 판단 근거를 남긴다."""
    by = {}
    for s in rows:
        p = s.split("|")
        ts, vol = p[0], p[-1]
        if vol in ("null", ""):
            continue
        d, hm = ts[:8], int(ts[8:12]) if len(ts) >= 12 else -1
        v = int(float(vol))
        b = by.setdefault(d, {"reg": 0, "close_auction": 0, "after": 0, "pre": 0, "n": 0, "first": ts, "last": ts})
        b["n"] += 1
        b["last"] = ts
        if hm < 900:
            b["pre"] += v
        elif hm <= 1530:
            b["reg"] += v
        elif hm < 1600:
            b["close_auction"] += v
        else:
            b["after"] += v
    return by


for c in CODES:
    try:
        out["daily"][c] = fdr_daily(c)
    except Exception as e:
        out["errors"][f"{c}:daily"] = repr(e)
    try:
        rows = naver_minute(c)
        out["minute"][c] = bucket(rows)
        if c == CODES[0]:
            out["raw"]["fchart_minute_sample_head"] = rows[:3]
            out["raw"]["fchart_minute_sample_tail"] = rows[-40:]
    except Exception as e:
        out["errors"][f"{c}:minute"] = traceback.format_exc()[-400:]

for day in ["20261218", "20261217"]:
    try:
        st, txt = naver_api_minute("005930", day)
        out["raw"][f"api_minute_{day}"] = {"status": st, "head": txt[:800], "tail": txt[-800:]}
    except Exception as e:
        out["errors"][f"api_minute_{day}"] = repr(e)

try:
    r = requests.get("https://polling.finance.naver.com/api/realtime/domestic/stock/005930", headers=UA, timeout=20)
    out["raw"]["polling"] = r.text[:1500]
except Exception as e:
    out["errors"]["polling"] = repr(e)

# 비교표: fchart 분봉 거래량은 그날 누적값이다. 시각별 누적을 일봉과 비교한다.
def fdr_daily_full(code):
    import FinanceDataReader as fdr
    df = fdr.DataReader(code, "2026-12-10")
    return {str(i)[:10]: (int(r.Volume), float(r.Close)) for i, r in df.iterrows()}


def cum_at(rows, d8):
    pts = {}
    for s in rows:
        p = s.split("|")
        if not p[0].startswith(d8) or p[-1] in ("null", ""):
            continue
        hm = int(p[0][8:12])
        for name, lim in (("c1530", 1530), ("c1600", 1600), ("c1531", 1531), ("c1535", 1535), ("c1800", 1800), ("c1830", 1830), ("c2000", 2400)):
            if hm <= lim:
                pts[name] = (int(float(p[-1])), float(p[4]) if p[4] != "null" else None)
    return pts


lines = ["| 종목 | 날짜 | 일봉 종가 | 15:30가 | 15:31가 | 15:35가 | 16:00가 | 18:30가 | 최종가 | 네이버 종가(12-18) |", "|---|---|---|---|---|---|---|---|---|---|"]
lines0 = ["| 종목 | 날짜 | 일봉 거래량 | 15:30 누적 | 16:00 누적 | 18:30 누적 | 최종 누적 | 18:30/일봉 | 일봉 종가 | 15:30 가격 | 최종 가격 |",
         "|---|---|---|---|---|---|---|---|---|---|---|"]
pc = {}
for c in CODES:
    try:
        rows = naver_minute(c)
        dd = fdr_daily_full(c)
        pj = requests.get(f"https://polling.finance.naver.com/api/realtime/domestic/stock/{c}", headers=UA, timeout=20).json()["datas"][0]
        pc[c] = (pj.get("closePrice"), (pj.get("overMarketPriceInfo") or {}).get("overPrice"))
    except Exception as e:
        out["errors"][f"{c}:cmp"] = repr(e)
        continue
    for d in ["2026-12-16", "2026-12-17", "2026-12-18"]:
        pts = cum_at(rows, d.replace("-", ""))
        dv, dc = dd.get(d, (None, None))
        g = lambda k, i=0: pts.get(k, (None, None))[i]
        r = f"{g('c1830') / dv:.3f}" if dv and g('c1830') else "-"
        lines.append(f"| {c} | {d} | {dc} | {g('c1530', 1)} | {g('c1531', 1)} | {g('c1535', 1)} | {g('c1600', 1)} | {g('c1830', 1)} | {g('c2000', 1)} | {pc.get(c) if d == '2026-12-18' else ''} |")
        lines0.append(f"| {c} | {d} | {dv} | {g('c1530')} | {g('c1600')} | {g('c1830')} | {g('c2000')} | {r} | {dc} | {g('c1530', 1)} | {g('c2000', 1)} |")
out["table"] = lines
try:
    r = requests.get("https://polling.finance.naver.com/api/realtime/domestic/stock/005930", headers=UA, timeout=20)
    dj = r.json()["datas"][0]
    out["raw"]["polling_keys"] = {k: (v if not isinstance(v, dict) else v) for k, v in dj.items()
                                  if k in ("closePrice", "accumulatedTradingVolume", "overMarketPriceInfo", "localTradedAt")}
except Exception as e:
    out["errors"]["polling2"] = repr(e)
for k in list(out["raw"]):
    if k.startswith("api_minute") or k.startswith("fchart_minute") or k == "polling":
        out["raw"].pop(k)
json.dump(out, open("aftermarket_result.json", "w"), ensure_ascii=False, indent=1)
print("\n".join(lines))

def _notice(title: str, text: str):
    # 실행 기록 API(annotations)로 결과를 읽을 수 있게 남긴다
    for i in range(0, len(text), 3500):
        chunk = text[i:i + 3500].replace("%", "%25").replace("\r", "").replace("\n", "%0A")
        print(f"::notice title={title}-{i // 3500}::{chunk}")


_notice("table", "\n".join(lines))
_notice("raw", json.dumps(out["raw"], ensure_ascii=False)[:7000])
_notice("errors", json.dumps(out["errors"], ensure_ascii=False)[:3500] or "{}")
