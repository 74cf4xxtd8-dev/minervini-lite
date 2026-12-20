"""R1 사전 조사: 상장폐지 종목 일봉 출처 접속 시험 (연구 전용, 운영 코드와 무관).

GitHub Actions에서만 돈다(이 저장소의 클라우드 세션은 네이버·KRX에 접속할 수 없음).
결과: research/r1_delisted/results.json, results.md + check-run 주석(::notice).

시험하는 출처
  A. FinanceData/marcap (GitHub, KRX 전 종목 일별, 상장폐지 포함이라고 알려짐)
  B. 네이버 fchart sise.nhn (엔진이 FDR를 통해 쓰는 출처) / api.finance.naver.com siseJson
  C. FinanceDataReader DataReader(code) (= B) / DataReader('KRX-DELISTING:code') (= KRX 정보데이터시스템)
  D. KRX 정보데이터시스템(data.krx.co.kr) 직접, KIND 상장폐지현황
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import time
import traceback

import numpy as np
import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}
KRX_HDR = dict(UA, Referer="https://data.krx.co.kr/contents/MDC/MDI/outerLoader/index.cmd")
GH = {"Accept": "application/vnd.github+json"}
if os.environ.get("GH_TOKEN"):
    GH["Authorization"] = f"Bearer {os.environ['GH_TOKEN']}"

START = "2015-01-01"
TEST_FROM = pd.Timestamp("2016-01-01")
TODAY = pd.Timestamp((dt.datetime.utcnow() + dt.timedelta(hours=9)).date())

# 현재 상장 기준 종목(수정주가 비교용): 액면분할·무상증자·유상증자 이력이 있는 종목 위주
REFS = {
    "005930": "삼성전자(2018 50:1 분할)",
    "035720": "카카오(2021 5:1 분할)",
    "086520": "에코프로(2024 5:1 분할)",
    "247540": "에코프로비엠(무상증자)",
    "000660": "SK하이닉스",
    "006400": "삼성SDI(유상증자)",
}
# 목록을 못 받을 때 쓰는 예비 표본(알려진 상장폐지 종목)
FALLBACK = {
    "117930": "한진해운(2017 파산)",
    "036490": "SK머티리얼즈(2021 합병)",
    "091990": "셀트리온헬스케어(2024 합병)",
    "048260": "오스템임플란트(2023 자진)",
    "000060": "메리츠화재(2023 주식교환)",
    "008560": "메리츠증권(2023 주식교환)",
    "103130": "웅진에너지(2020 폐지)",
}

LOG: list[str] = []
NOTICES: list[tuple[str, str]] = []


def log(msg: str) -> None:
    print(msg, flush=True)
    LOG.append(msg)


def notice(title: str, msg: str) -> None:
    NOTICES.append((title, msg))


def http(method: str, url: str, timeout: float = 20, **kw):
    t = time.time()
    try:
        r = requests.request(method, url, timeout=timeout, **kw)
        return r, round(time.time() - t, 2), None
    except Exception as e:  # 접속 실패
        return None, round(time.time() - t, 2), f"{type(e).__name__}: {str(e)[:160]}"


def short(r, err):
    if r is None:
        return {"ok": False, "error": err}
    return {"ok": r.status_code == 200, "status": r.status_code, "len": len(r.content),
            "head": r.text[:160].replace("\n", " ") if r.content else ""}


# ---------------------------------------------------------------- 상장폐지 목록
def delisting_list(out: dict) -> pd.DataFrame | None:
    res = out.setdefault("delisting_list", {})
    df = None
    # 1) FDR StockListing('KRX-DELISTING'): KRX에서 날짜를 받은 뒤 GitHub 캐시 csv
    try:
        import FinanceDataReader as fdr
        t = time.time()
        d = fdr.StockListing("KRX-DELISTING")
        res["fdr_stocklisting"] = {"ok": len(d) > 0, "rows": int(len(d)), "sec": round(time.time() - t, 1),
                                   "cols": list(d.columns)[:20]}
        if len(d):
            df = d
    except Exception as e:
        res["fdr_stocklisting"] = {"ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"}
    # 2) GitHub 캐시를 날짜를 거슬러 직접
    base = ("https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/"
            "data/listing/delisting/{d}.csv")
    for k in range(0, 40):
        d = (TODAY - pd.Timedelta(days=k)).strftime("%Y-%m-%d")
        r, sec, err = http("GET", base.format(d=d))
        if r is not None and r.status_code == 200 and len(r.content) > 1000:
            c = pd.read_csv(io.StringIO(r.text), dtype={"Symbol": str, "ToSymbol": str})
            res["github_cache"] = {"ok": True, "file_date": d, "rows": int(len(c)), "cols": list(c.columns)}
            if df is None:
                df = c
            break
    else:
        res["github_cache"] = {"ok": False, "error": "최근 40일 파일 없음"}
    # 3) KRX 직접(MDCSTAT23801, 2년 단위)
    data = {"bld": "dbms/MDC/STAT/issue/MDCSTAT23801", "mktId": "ALL", "isuCd": "ALL", "isuCd2": "ALL",
            "strtDd": "20240101", "endDd": "20251231", "share": "1", "csvxls_isNo": "false"}
    r, sec, err = http("POST", "http://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd", data=data, headers=KRX_HDR)
    info = short(r, err)
    try:
        info["rows"] = len(r.json().get("output", []))
    except Exception:
        info["json"] = False
    res["krx_direct_MDCSTAT23801"] = info
    # 4) KIND 상장폐지현황
    kd = {"method": "searchDelCompanySub", "currentPageSize": "3000", "pageIndex": "1", "orderMode": "2",
          "orderStat": "D", "searchMode": "", "searchCodeType": "", "searchCorpName": "", "marketType": "",
          "fromDate": "2016-01-01", "toDate": TODAY.strftime("%Y-%m-%d")}
    r, sec, err = http("POST", "https://kind.krx.co.kr/investwarn/delcompany.do", data=kd,
                       headers=dict(UA, Referer="https://kind.krx.co.kr/investwarn/delcompany.do?method=searchDelCompanyMain"))
    info = short(r, err)
    if r is not None and r.status_code == 200:
        info["tr_count"] = r.text.count("<tr")
        try:
            t = pd.read_html(io.StringIO(r.text))[0]
            info["rows"] = int(len(t))
            info["cols"] = [str(c) for c in t.columns]
            info["sample"] = t.head(3).astype(str).values.tolist()
            res["_kind_df"] = t
        except Exception as e:
            info["parse_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    res["kind_delcompany"] = info
    return df


def classify(reason: str) -> str:
    s = str(reason)
    if re.search(r"합병|주식교환|이전|지주", s):
        return "합병·주식교환"
    if re.search(r"신청|자진|공개매수", s):
        return "자진(신청)"
    if re.search(r"감사|의견|자본|잠식|부도|파산|회생|상장적격|실질|관리|매출|공시|불성실|해산", s):
        return "부실·관리종목"
    return "기타"


def pick_sample(df: pd.DataFrame, n_per: int = 4) -> pd.DataFrame:
    d = df.copy()
    d["DelistingDate"] = pd.to_datetime(d["DelistingDate"], errors="coerce")
    d = d[(d["DelistingDate"] >= TEST_FROM) & (d["DelistingDate"] <= TODAY)]
    if "Market" in d:
        d = d[d["Market"].astype(str).str.contains("KOSPI|KOSDAQ|유가|코스닥", regex=True)]
    if "SecuGroup" in d:
        d = d[d["SecuGroup"].astype(str).str.contains("주권")]
    if "Kind" in d:
        d = d[~d["Kind"].astype(str).str.contains("우선")]
    d["Symbol"] = d["Symbol"].astype(str).str.zfill(6)
    d = d[d["Symbol"].str.match(r"^\d{5}0$")]  # 보통주 코드
    d["cat"] = d["Reason"].map(classify)
    picks = []
    for cat, g in d.groupby("cat"):
        g = g.sort_values("DelistingDate")
        idx = np.unique(np.linspace(0, len(g) - 1, min(n_per, len(g))).round().astype(int))
        picks.append(g.iloc[idx])
    return pd.concat(picks), d


# ---------------------------------------------------------------- 가격 출처
def naver_sise(code: str) -> pd.DataFrame:
    url = f"https://fchart.stock.naver.com/sise.nhn?timeframe=day&count=6000&requestType=0&symbol={code}"
    r = requests.get(url, headers=UA, timeout=20)
    items = re.findall(r'<item data="(.*?)" />', r.text)
    if not items:
        return pd.DataFrame()
    df = pd.read_csv(io.StringIO("\n".join(items)), sep="|", header=None, dtype={0: str})
    df.columns = ["Date", "Open", "High", "Low", "Close", "Volume"]
    df["Date"] = pd.to_datetime(df["Date"], format="%Y%m%d")
    return df.set_index("Date").sort_index()


def naver_sisejson(code: str) -> pd.DataFrame:
    url = (f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1"
           f"&startTime=20150101&endTime={TODAY:%Y%m%d}&timeframe=day")
    r = requests.get(url, headers=UA, timeout=20)
    rows = re.findall(r'\["(\d{8})",\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)', r.text)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
    df["Date"] = pd.to_datetime(df["Date"], format="%Y%m%d")
    return df.set_index("Date").astype(float).sort_index()


def fdr_krx_delisting(code: str) -> pd.DataFrame:
    import FinanceDataReader as fdr
    return fdr.DataReader(f"KRX-DELISTING:{code}", START)


def describe(df: pd.DataFrame | None, delist: pd.Timestamp | None = None) -> dict:
    if df is None or len(df) == 0:
        return {"rows": 0}
    d = {"rows": int(len(df)), "first": str(df.index.min().date()), "last": str(df.index.max().date())}
    if "Volume" in df:
        d["vol_pos"] = round(float((pd.to_numeric(df["Volume"], errors="coerce") > 0).mean()), 3)
    if delist is not None and pd.notna(delist):
        d["gap_days_to_delist"] = int((delist - df.index.max()).days)
    return d


# ---------------------------------------------------------------- marcap
def marcap_files(out: dict) -> list[dict]:
    res = out.setdefault("marcap", {})
    r, _, err = http("GET", "https://api.github.com/repos/FinanceData/marcap", headers=GH)
    if r is not None and r.status_code == 200:
        j = r.json()
        res["repo"] = {k: j.get(k) for k in ["pushed_at", "updated_at", "size", "description", "default_branch"]}
        res["repo"]["license"] = (j.get("license") or {}).get("spdx_id")
    files = []
    for path in ["data", ""]:
        r, _, err = http("GET", f"https://api.github.com/repos/FinanceData/marcap/contents/{path}", headers=GH)
        if r is not None and r.status_code == 200:
            ls = r.json()
            if path == "":
                res["root"] = [x["name"] for x in ls]
            else:
                files = [x for x in ls if x["type"] == "file"]
                res["data_files"] = [(x["name"], x["size"]) for x in files][-40:]
    # 라이선스 원문 첫 줄
    for name in ["LICENSE", "LICENSE.md", "LICENSE.txt"]:
        r, _, _ = http("GET", f"https://raw.githubusercontent.com/FinanceData/marcap/master/{name}")
        if r is not None and r.status_code == 200:
            res["license_head"] = r.text[:300]
            break
    r, _, _ = http("GET", "https://raw.githubusercontent.com/FinanceData/marcap/master/README.md")
    if r is not None and r.status_code == 200:
        txt = r.text
        res["readme_len"] = len(txt)
        keep = [ln for ln in txt.splitlines() if re.search(r"수정|adjust|라이선스|License|license|상장폐지|폐지|컬럼|column|업데이트|갱신|MIT|Apache|CC", ln)]
        res["readme_lines"] = keep[:40]
    return files


def load_marcap(files: list[dict], codes: set[str], out: dict) -> tuple[pd.DataFrame, dict, dict]:
    """연도 파일을 읽어 codes 종목만 남긴다. 종목별 마지막 거래일(전체)도 기록."""
    res = out["marcap"]
    keep = []
    last_date: dict[str, pd.Timestamp] = {}
    per_year = {}
    yrs = []
    for f in files:
        m = re.search(r"(\d{4})", f["name"])
        if m and 2015 <= int(m.group(1)) <= TODAY.year:
            yrs.append((int(m.group(1)), f))
    for y, f in sorted(yrs, key=lambda x: x[0]):
        url = f.get("download_url")
        t = time.time()
        try:
            if f["name"].endswith(".parquet"):
                df = pd.read_parquet(io.BytesIO(requests.get(url, timeout=120).content))
            else:
                df = pd.read_csv(url, dtype={"Code": str}, low_memory=False)
        except Exception as e:
            per_year[y] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
            continue
        if "columns" not in res:
            res["columns"] = list(df.columns)
            res["head"] = df.head(2).astype(str).values.tolist()
        df["Code"] = df["Code"].astype(str).str.zfill(6)
        df["Date"] = pd.to_datetime(df["Date"])
        per_year[y] = {"rows": int(len(df)), "codes": int(df["Code"].nunique()),
                       "last": str(df["Date"].max().date()), "sec": round(time.time() - t, 1),
                       "mb": round(f["size"] / 1e6, 1)}
        g = df.groupby("Code")["Date"].max()
        for c, d in g.items():
            if c not in last_date or d > last_date[c]:
                last_date[c] = d
        keep.append(df[df["Code"].isin(codes)])
        log(f"marcap {y}: {per_year[y]}")
    res["per_year"] = per_year
    return (pd.concat(keep) if keep else pd.DataFrame()), last_date, per_year


def marcap_adjusted(g: pd.DataFrame) -> pd.DataFrame:
    """KRX 대비(Changes)는 기준가(권리락·분할 반영) 대비라서, 기준가/전일종가로 수정계수를 만든다."""
    g = g.sort_values("Date").set_index("Date")
    close = pd.to_numeric(g["Close"], errors="coerce")
    chg_col = next((c for c in ["Changes", "Change", "Chg"] if c in g), None)
    if chg_col is None:
        return pd.DataFrame()
    base = close - pd.to_numeric(g[chg_col], errors="coerce")
    ratio = (base / close.shift(1)).fillna(1.0)
    # 반올림 잡음(호가단위) 제거: 0.5% 안쪽은 1로
    ratio = ratio.where((ratio - 1).abs() > 0.005, 1.0)
    # 뒤에서부터 누적: t 이전 가격에 t 이후 계수를 곱한다
    factor = ratio[::-1].cumprod()[::-1].shift(-1).fillna(1.0)
    adj = pd.DataFrame({k: pd.to_numeric(g[k], errors="coerce") * factor for k in ["Open", "High", "Low", "Close"]})
    adj["Volume"] = pd.to_numeric(g["Volume"], errors="coerce") / factor
    adj.attrs["events"] = [(str(d.date()), round(float(v), 4)) for d, v in ratio[ratio != 1.0].items()]
    return adj


def compare(a: pd.Series, b: pd.Series) -> dict:
    j = pd.concat([a, b], axis=1, keys=["a", "b"]).dropna()
    j = j[(j.index >= TEST_FROM) & (j["a"] > 0) & (j["b"] > 0)]
    if len(j) == 0:
        return {"n": 0}
    r = (j["a"] / j["b"] - 1).abs()
    return {"n": int(len(j)), "match_0.5%": round(float((r < 0.005).mean()), 4),
            "median_abs": round(float(r.median()), 5), "max_abs": round(float(r.max()), 4),
            "first_mismatch": str(r[r >= 0.005].index.min().date()) if (r >= 0.005).any() else None,
            "last_mismatch": str(r[r >= 0.005].index.max().date()) if (r >= 0.005).any() else None}


# ---------------------------------------------------------------- 약관·robots
def terms(out: dict) -> None:
    res = out.setdefault("terms", {})
    for repo in ["FinanceData/marcap", "FinanceData/fdr_krx_data_cache", "FinanceData/FinanceDataReader"]:
        r, _, err = http("GET", f"https://api.github.com/repos/{repo}", headers=GH)
        if r is not None and r.status_code == 200:
            j = r.json()
            res[repo] = {"license": (j.get("license") or {}).get("spdx_id"), "pushed_at": j.get("pushed_at")}
        else:
            res[repo] = short(r, err)
    for host in ["https://fchart.stock.naver.com", "https://api.finance.naver.com", "https://finance.naver.com",
                 "https://data.krx.co.kr", "https://kind.krx.co.kr"]:
        r, _, err = http("GET", host + "/robots.txt", headers=UA, timeout=10)
        res["robots " + host] = (r.text[:300] if r is not None and r.status_code == 200 else short(r, err))


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/r1_delisted")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    out: dict = {"run_at_kst": str(dt.datetime.utcnow() + dt.timedelta(hours=9)), "today": str(TODAY.date())}
    t0 = time.time()

    try:
        terms(out)
    except Exception as e:
        out["terms_error"] = repr(e)

    # 1) 상장폐지 목록
    dl = None
    try:
        dl = delisting_list(out)
    except Exception:
        out["delisting_list_error"] = traceback.format_exc()[-600:]
    kind_df = out.get("delisting_list", {}).pop("_kind_df", None)
    sample = pd.DataFrame()
    universe = pd.DataFrame()
    if dl is not None and len(dl):
        try:
            sample, universe = pick_sample(dl)
            cats = universe["cat"].value_counts().to_dict()
            years = universe["DelistingDate"].dt.year.value_counts().sort_index().to_dict()
            out["delisting_universe"] = {"n_2016_on_common": int(len(universe)), "by_cat": cats,
                                         "by_year": {int(k): int(v) for k, v in years.items()},
                                         "reason_top": universe["Reason"].astype(str).value_counts().head(15).to_dict()}
        except Exception:
            out["pick_error"] = traceback.format_exc()[-600:]
    rows = []
    if len(sample):
        for _, s in sample.iterrows():
            rows.append({"code": s["Symbol"], "name": str(s.get("Name")), "market": str(s.get("Market")),
                         "delist": str(pd.Timestamp(s["DelistingDate"]).date()), "reason": str(s.get("Reason"))[:60],
                         "cat": s["cat"], "to": str(s.get("ToSymbol", ""))})
    have = {r["code"] for r in rows}
    for c, nm in FALLBACK.items():
        if c not in have:
            dd = None
            if len(universe) and c in set(universe["Symbol"]):
                u = universe[universe["Symbol"] == c].iloc[0]
                dd, rs, cat = str(u["DelistingDate"].date()), str(u["Reason"])[:60], u["cat"]
            else:
                rs, cat = nm, "예비"
            rows.append({"code": c, "name": nm, "market": "", "delist": dd, "reason": rs, "cat": cat, "to": ""})
    log(f"표본 {len(rows)}종목")

    # 2) 네이버·FDR·KRX
    per = {}
    naver_frames = {}
    for r in rows + [{"code": c, "name": n, "delist": None, "ref": True} for c, n in REFS.items()]:
        c = r["code"]
        dd = pd.Timestamp(r["delist"]) if r.get("delist") else None
        p = {}
        for name, fn in [("naver_sise", naver_sise), ("naver_sisejson", naver_sisejson)]:
            t = time.time()
            try:
                df = fn(c)
                p[name] = describe(df, dd)
                p[name]["sec"] = round(time.time() - t, 2)
                if name == "naver_sise" and len(df):
                    naver_frames[c] = df
                if name == "naver_sisejson" and len(df) and c in naver_frames:
                    p["sise_vs_sisejson"] = compare(df["Close"], naver_frames[c]["Close"])
            except Exception as e:
                p[name] = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        if not r.get("ref") or c == "005930":
            t = time.time()
            try:
                df = fdr_krx_delisting(c)
                p["fdr_krx_delisting"] = describe(df, dd)
                p["fdr_krx_delisting"]["sec"] = round(time.time() - t, 2)
                if len(df):
                    p["_krx_df"] = df
            except Exception as e:
                p["fdr_krx_delisting"] = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
        per[c] = p
        time.sleep(0.2)

    # 3) marcap
    codes = {r["code"] for r in rows} | set(REFS)
    mc = pd.DataFrame()
    last_date = {}
    try:
        files = marcap_files(out)
        if files and time.time() - t0 < 600:
            mc, last_date, _ = load_marcap(files, codes, out)
    except Exception:
        out["marcap_error"] = traceback.format_exc()[-800:]

    # 상장폐지 목록 전체 대비 marcap 수록률(폐지일 30일 이내 마지막 거래 존재)
    if len(universe) and last_date:
        ld = universe["Symbol"].map(lambda c: last_date.get(c))
        gap = (universe["DelistingDate"] - pd.to_datetime(ld)).dt.days
        within = gap.between(-3, 60)
        out["marcap"]["coverage"] = {
            "universe": int(len(universe)), "present_any": int(ld.notna().sum()),
            "last_trade_within_60d_of_delist": int(within.sum()),
            "by_cat": universe.assign(ok=within).groupby("cat")["ok"].mean().round(3).to_dict(),
            "gap_quantiles": gap.dropna().quantile([0.1, 0.5, 0.9]).round(0).to_dict(),
        }

    # 4) 표본별 marcap + 수정주가 비교
    for r in rows + [{"code": c, "name": n, "delist": None} for c, n in REFS.items()]:
        c = r["code"]
        p = per.setdefault(c, {})
        dd = pd.Timestamp(r["delist"]) if r.get("delist") else None
        g = mc[mc["Code"] == c] if len(mc) else pd.DataFrame()
        if len(g):
            raw = g.sort_values("Date").set_index("Date")
            p["marcap"] = describe(raw[["Close", "Volume"]], dd)
            adj = marcap_adjusted(g)
            p["marcap_adj_events"] = adj.attrs.get("events", [])[:12] if len(adj) else "no Changes col"
            if c in naver_frames:
                nv = naver_frames[c]["Close"]
                p["naver_vs_marcap_raw"] = compare(nv, pd.to_numeric(raw["Close"], errors="coerce"))
                if len(adj):
                    p["naver_vs_marcap_adj"] = compare(nv, adj["Close"])
                    p["naver_vs_marcap_adj_vol"] = compare(naver_frames[c]["Volume"].astype(float), adj["Volume"])
            kd = p.get("_krx_df")
            if kd is not None and len(kd):
                p["krxdelist_vs_marcap_raw"] = compare(pd.to_numeric(kd["Close"], errors="coerce"),
                                                       pd.to_numeric(raw["Close"], errors="coerce"))
        else:
            p["marcap"] = {"rows": 0}
        p.pop("_krx_df", None)
    for r in rows:
        r.update(per.get(r["code"], {}))
    out["sample"] = rows
    out["refs"] = {c: dict(name=n, **per.get(c, {})) for c, n in REFS.items()}
    out["elapsed_sec"] = round(time.time() - t0, 1)

    # 저장
    with open(os.path.join(a.out, "results.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    write_md(out, os.path.join(a.out, "results.md"))

    # 주석(단계당 10개 한도 → 핵심만)
    dlr = out.get("delisting_list", {})
    notice("delisting list", "; ".join(f"{k}={v.get('ok')}/{v.get('rows', v.get('status', v.get('error','')))}"
                                        for k, v in dlr.items() if isinstance(v, dict)))
    notice("universe", json.dumps(out.get("delisting_universe", {}).get("by_cat", {}), ensure_ascii=False))

    def cnt(key):
        return sum(1 for r in rows if r.get(key, {}).get("rows", 0) > 0)
    notice("delisted sample coverage", f"n={len(rows)} naver_sise={cnt('naver_sise')} naver_sisejson={cnt('naver_sisejson')} "
           f"fdr_krx_delisting={cnt('fdr_krx_delisting')} marcap={cnt('marcap')}")
    notice("marcap", json.dumps({k: out.get("marcap", {}).get(k) for k in ["repo", "coverage"]}, ensure_ascii=False, default=str)[:900])
    notice("marcap cols", str(out.get("marcap", {}).get("columns")) + " last=" +
           str(max([v.get("last", "") for v in out.get("marcap", {}).get("per_year", {}).values()] or [""])))
    refl = []
    for c, v in out["refs"].items():
        refl.append(f"{c} raw={v.get('naver_vs_marcap_raw', {}).get('match_0.5%')} adj={v.get('naver_vs_marcap_adj', {}).get('match_0.5%')} "
                    f"vol={v.get('naver_vs_marcap_adj_vol', {}).get('match_0.5%')}")
    notice("adj consistency (naver vs marcap)", " | ".join(refl))
    smp = [f"{r['code']}:{r.get('delist')}:{r['cat'][:2]}:nv{r.get('naver_sise',{}).get('rows',0)}"
           f":mc{r.get('marcap',{}).get('rows',0)}g{r.get('marcap',{}).get('gap_days_to_delist','')}"
           f":kx{r.get('fdr_krx_delisting',{}).get('rows', 'E')}" for r in rows]
    notice("sample", " ".join(smp)[:1000])
    notice("elapsed", f"{out['elapsed_sec']}s")
    for t, m in NOTICES:
        m = m.replace("%", "%25").replace("\r", "").replace("\n", " ")
        print(f"::notice title={t}::{m}")
    return 0


def write_md(out: dict, path: str) -> None:
    L = [f"# R1 상장폐지 출처 접속 시험 원자료 ({out['today']})", ""]
    L.append("## 상장폐지 목록 출처")
    for k, v in out.get("delisting_list", {}).items():
        L.append(f"- {k}: `{json.dumps(v, ensure_ascii=False, default=str)[:400]}`")
    L.append("")
    L.append(f"- 2016년 이후 보통주 상장폐지: `{json.dumps(out.get('delisting_universe', {}), ensure_ascii=False)[:1200]}`")
    L += ["", "## 표본(상장폐지)", "",
          "| 코드 | 이름 | 폐지일 | 분류 | 사유 | 네이버 sise 행 | siseJson 행 | KRX-DELISTING 행 | marcap 행 | marcap 마지막→폐지일(일) | 네이버 vs marcap수정 일치 |",
          "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in out.get("sample", []):
        L.append(f"| {r['code']} | {r['name']} | {r.get('delist')} | {r['cat']} | {r['reason']} | "
                 f"{r.get('naver_sise', {}).get('rows', 'E')} | {r.get('naver_sisejson', {}).get('rows', 'E')} | "
                 f"{r.get('fdr_krx_delisting', {}).get('rows', r.get('fdr_krx_delisting', {}).get('error', ''))} | "
                 f"{r.get('marcap', {}).get('rows', 0)} ({r.get('marcap', {}).get('first', '')}~{r.get('marcap', {}).get('last', '')}) | "
                 f"{r.get('marcap', {}).get('gap_days_to_delist', '')} | {r.get('naver_vs_marcap_adj', {}).get('match_0.5%', '')} |")
    L += ["", "## 기준 종목(현재 상장) 수정주가 비교", "",
          "| 코드 | 이름 | 네이버 행 | 네이버 vs marcap 원주가 | 네이버 vs marcap 수정(계산) | 거래량(수정) | 수정 사건 |", "|---|---|---|---|---|---|---|"]
    for c, v in out.get("refs", {}).items():
        L.append(f"| {c} | {v['name']} | {v.get('naver_sise', {}).get('rows')} | {v.get('naver_vs_marcap_raw')} | "
                 f"{v.get('naver_vs_marcap_adj')} | {v.get('naver_vs_marcap_adj_vol', {}).get('match_0.5%')} | {str(v.get('marcap_adj_events'))[:200]} |")
    L += ["", "## marcap", "", "```", json.dumps(out.get("marcap", {}), ensure_ascii=False, indent=1, default=str)[:6000], "```",
          "", "## 약관·robots", "", "```", json.dumps(out.get("terms", {}), ensure_ascii=False, indent=1)[:4000], "```", ""]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L))


if __name__ == "__main__":
    sys.exit(main())
