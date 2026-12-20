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


# ---------------------------------------------------------------- 2차 시험
def raw_naver_day(code: str, pages: list[int]) -> pd.DataFrame:
    """네이버 일별시세 페이지(finance.naver.com/item/sise_day). 수정 전 실제 가격으로 알려짐 → 비교용."""
    out = []
    for pg in pages:
        r = requests.get(f"https://finance.naver.com/item/sise_day.naver?code={code}&page={pg}",
                         headers=dict(UA, Referer="https://finance.naver.com/"), timeout=20)
        try:
            t = pd.read_html(io.StringIO(r.text))[0].dropna()
        except Exception:
            continue
        t.columns = ["Date", "Close", "Diff", "Open", "High", "Low", "Volume"]
        out.append(t)
    if not out:
        return pd.DataFrame()
    df = pd.concat(out)
    df["Date"] = pd.to_datetime(df["Date"], format="%Y.%m.%d", errors="coerce")
    df = df.dropna(subset=["Date"]).drop_duplicates("Date").set_index("Date").sort_index()
    for c in ["Close", "Open", "High", "Low", "Volume"]:
        df[c] = pd.to_numeric(df[c].astype(str).str.replace(",", ""), errors="coerce")
    return df


def sisejson_range(code: str, start: str) -> pd.DataFrame:
    url = (f"https://api.finance.naver.com/siseJson.naver?symbol={code}&requestType=1"
           f"&startTime={start}&endTime={TODAY:%Y%m%d}&timeframe=day")
    r = requests.get(url, headers=UA, timeout=30)
    rows = re.findall(r'\["(\d{8})",\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+),\s*([\d.]+)', r.text)
    df = pd.DataFrame(rows, columns=["Date", "Open", "High", "Low", "Close", "Volume"])
    if len(df) == 0:
        return df
    df["Date"] = pd.to_datetime(df["Date"], format="%Y%m%d")
    return df.set_index("Date").astype(float).sort_index()


def krx_raw(out: dict) -> None:
    res = out.setdefault("krx_direct", {})
    for scheme in ["http", "https"]:
        url = f"{scheme}://data.krx.co.kr/comm/bldAttendant/getJsonData.cmd"
        r, sec, err = http("POST", url, timeout=40, headers=KRX_HDR,
                           data={"mktsel": "ALL", "searchText": "", "bld": "dbms/comm/finder/finder_listdelisu"})
        res[f"finder_listdelisu_{scheme}"] = dict(short(r, err), sec=sec)
        r, sec, err = http("POST", url, timeout=40, headers=KRX_HDR,
                           data={"bld": "dbms/MDC/STAT/issue/MDCSTAT23801", "mktId": "ALL", "isuCd": "ALL",
                                 "isuCd2": "ALL", "strtDd": "20240101", "endDd": "20241231", "share": "1",
                                 "csvxls_isNo": "false"})
        res[f"MDCSTAT23801_{scheme}"] = dict(short(r, err), sec=sec)
    r, sec, err = http("GET", "https://data.krx.co.kr/contents/MDC/MDI/mdiLoader/index.cmd", timeout=30, headers=UA)
    res["main_page"] = dict(short(r, err), sec=sec)


def github_alt(out: dict) -> None:
    res = out.setdefault("github_alt", {})
    r, _, err = http("GET", "https://api.github.com/users/FinanceData/repos?per_page=100&sort=pushed", headers=GH)
    if r is not None and r.status_code == 200:
        res["financedata_repos"] = [(x["name"], x["pushed_at"][:10], x.get("size")) for x in r.json()][:60]
    r, _, err = http("GET", "https://api.github.com/search/repositories?q=marcap&sort=stars&per_page=15", headers=GH)
    if r is not None and r.status_code == 200:
        res["search_marcap"] = [(x["full_name"], x["pushed_at"][:10], x.get("stargazers_count"), (x.get("license") or {}).get("spdx_id"))
                                for x in r.json().get("items", [])]
    # fdr_krx_data_cache 구조(상장목록 일별 스냅샷이 언제부터 있는지)
    r, _, err = http("GET", "https://api.github.com/repos/FinanceData/fdr_krx_data_cache/git/trees/master", headers=GH)
    if r is not None and r.status_code == 200:
        top = {x["path"]: x["sha"] for x in r.json()["tree"]}
        res["cache_top"] = list(top)
        if "data" in top:
            r2, _, _ = http("GET", f"https://api.github.com/repos/FinanceData/fdr_krx_data_cache/git/trees/{top['data']}", headers=GH)
            data = {x["path"]: x["sha"] for x in r2.json()["tree"]}
            res["cache_data"] = list(data)
            for sub in ["listing", "marcap", "price", "stock"]:
                if sub in data:
                    r3, _, _ = http("GET", f"https://api.github.com/repos/FinanceData/fdr_krx_data_cache/git/trees/{data[sub]}", headers=GH)
                    ent = {x["path"]: x["sha"] for x in r3.json()["tree"]}
                    res[f"cache_{sub}"] = list(ent)[:30]
                    for k, sha in list(ent.items())[:12]:
                        r4, _, _ = http("GET", f"https://api.github.com/repos/FinanceData/fdr_krx_data_cache/git/trees/{sha}", headers=GH)
                        if r4 is not None and r4.status_code == 200:
                            names = sorted(x["path"] for x in r4.json()["tree"])
                            res[f"cache_{sub}/{k}"] = {"n": len(names), "first": names[:3], "last": names[-2:],
                                                       "truncated": r4.json().get("truncated")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/r1_delisted")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    prev = {}
    p1 = os.path.join(a.out, "results_run1.json")
    if os.path.exists(p1):
        prev = json.load(open(p1, encoding="utf-8"))
    pj = os.path.join(a.out, "results.json")
    out: dict = {"run_at_kst": str(dt.datetime.utcnow() + dt.timedelta(hours=9)), "today": str(TODAY.date())}
    t0 = time.time()
    for name, fn in [("terms", terms), ("krx", krx_raw), ("github_alt", github_alt)]:
        try:
            fn(out)
        except Exception:
            out[f"{name}_error"] = traceback.format_exc()[-500:]

    # 상장폐지 목록(FDR 캐시) 전체 분포 + KIND 연도 분포
    import FinanceDataReader as fdr
    dl = fdr.StockListing("KRX-DELISTING")
    dl["DelistingDate"] = pd.to_datetime(dl["DelistingDate"], errors="coerce")
    d16 = dl[dl["DelistingDate"] >= TEST_FROM]
    out["fdr_delisting_all_2016"] = {
        "n": int(len(d16)),
        "by_year": d16["DelistingDate"].dt.year.value_counts().sort_index().astype(int).to_dict(),
        "by_market": d16["Market"].astype(str).value_counts().to_dict(),
        "by_secugroup": d16["SecuGroup"].astype(str).value_counts().head(8).to_dict(),
        "by_kind": d16["Kind"].astype(str).value_counts().head(8).to_dict(),
        "min_date_all": str(dl["DelistingDate"].min().date()), "n_all": int(len(dl)),
        "by_year_all_tail": dl["DelistingDate"].dt.year.value_counts().sort_index().astype(int).tail(20).to_dict(),
    }
    try:
        kd = {"method": "searchDelCompanySub", "currentPageSize": "5000", "pageIndex": "1", "orderMode": "2",
              "orderStat": "D", "searchMode": "", "searchCodeType": "", "searchCorpName": "", "marketType": "",
              "fromDate": "2016-01-01", "toDate": TODAY.strftime("%Y-%m-%d")}
        r = requests.post("https://kind.krx.co.kr/investwarn/delcompany.do", data=kd, timeout=30,
                          headers=dict(UA, Referer="https://kind.krx.co.kr/investwarn/delcompany.do?method=searchDelCompanyMain"))
        k = pd.read_html(io.StringIO(r.text))[0]
        k.columns = ["No", "Name", "Date", "Reason", "Note"][:len(k.columns)]
        k["Date"] = pd.to_datetime(k["Date"], errors="coerce")
        names16 = set(d16["Name"].astype(str))
        out["kind_2016"] = {"n": int(len(k)), "by_year": k["Date"].dt.year.value_counts().sort_index().astype(int).to_dict(),
                            "name_in_fdr": int(k["Name"].astype(str).isin(names16).sum()),
                            "not_in_fdr_sample": k[~k["Name"].astype(str).isin(names16)].head(12)[["Name", "Date", "Reason"]].astype(str).values.tolist()}
    except Exception:
        out["kind_error"] = traceback.format_exc()[-400:]

    # 표본 판정 대상: 2016년 이후 보통주(주권, 코드 끝 0) 전체 → 네이버 siseJson 수록률
    u = d16.copy()
    u["Symbol"] = u["Symbol"].astype(str).str.zfill(6)
    u = u[u["Symbol"].str.match(r"^\d{5}0$") & u["Market"].astype(str).str.contains("KOSPI|KOSDAQ")]
    u["cat"] = u["Reason"].map(classify)
    u["spac"] = u["Name"].astype(str).str.contains("스팩|SPAC", case=False)
    from concurrent.futures import ThreadPoolExecutor

    def one(row):
        try:
            df = sisejson_range(row.Symbol, "20150101")
        except Exception as e:
            return row.Symbol, {"err": type(e).__name__}
        d = describe(df, row.DelistingDate)
        return row.Symbol, d

    t = time.time()
    with ThreadPoolExecutor(6) as ex:
        res = dict(ex.map(one, list(u.itertuples())))
    u["rows"] = u["Symbol"].map(lambda c: res.get(c, {}).get("rows", 0))
    u["gap"] = u["Symbol"].map(lambda c: res.get(c, {}).get("gap_days_to_delist"))
    u["ok"] = (u["rows"] > 0) & u["gap"].between(0, 10)
    out["naver_universe"] = {
        "n": int(len(u)), "sec": round(time.time() - t, 1), "errors": sum(1 for v in res.values() if "err" in v),
        "has_rows": int((u["rows"] > 0).sum()), "ok_last_within_10d": int(u["ok"].sum()),
        "by_cat": u.groupby("cat")["ok"].agg(["mean", "size"]).round(3).to_dict(),
        "by_year": u.groupby(u["DelistingDate"].dt.year)["ok"].agg(["mean", "size"]).round(3).to_dict(),
        "spac": int(u["spac"].sum()), "non_spac_ok": round(float(u.loc[~u["spac"], "ok"].mean()), 3),
        "fail_list": u.loc[~u["ok"], ["Symbol", "Name", "DelistingDate", "Reason", "rows", "gap"]].astype(str).values.tolist()[:40],
        "gap_quantiles": u["gap"].dropna().quantile([0.5, 0.9, 1.0]).to_dict(),
    }
    log(f"naver universe: {out['naver_universe']['ok_last_within_10d']}/{len(u)}")

    # 네이버 sise.nhn 3000행 한도, siseJson 긴 구간
    lim = {}
    for c in ["005930", "003940", "008020"]:
        try:
            lim[c] = {"sise_count6000": describe(naver_sise(c)), "sisejson_1990": describe(sisejson_range(c, "19900101"))}
        except Exception as e:
            lim[c] = repr(e)
    out["naver_limits"] = lim

    # 수정주가 여부: 네이버 차트(sise/siseJson) vs 네이버 일별시세 페이지 vs 알려진 원주가
    adj = {}
    known = {"005930": [("2018-04-30", 2650000), ("2016-01-04", 1205000)], "035720": [("2021-04-09", 559000)]}
    for c in ["005930", "035720"]:
        sj = sisejson_range(c, "20150101")
        adj[c] = {"sisejson": {d: float(sj["Close"].get(pd.Timestamp(d), np.nan)) for d, _ in known[c]},
                  "known_raw": dict(known[c]),
                  "vol": {d: float(sj["Volume"].get(pd.Timestamp(d), np.nan)) for d, _ in known[c]}}
    # 일별시세 페이지(최근 3페이지)와 차트 비교: 같은 날 같은 값인지
    for c in ["005930", "048260", "117930"]:
        try:
            rd = raw_naver_day(c, [1, 2, 3])
            sj = sisejson_range(c, "20150101")
            adj[f"{c}_sise_day"] = {"rows": int(len(rd)), "range": [str(rd.index.min().date()) if len(rd) else None,
                                                                    str(rd.index.max().date()) if len(rd) else None],
                                    "vs_chart_close": compare(rd["Close"], sj["Close"]) if len(rd) else None}
        except Exception as e:
            adj[f"{c}_sise_day"] = repr(e)[:200]
    # 상장폐지 종목의 과거 분할·무상증자가 차트에 반영돼 있는지: 하루 등락이 -45%보다 큰 날(가격제한폭 30% 밖) 찾기
    sample_codes = u[~u["spac"]].sort_values("DelistingDate")["Symbol"].tolist()
    t = time.time()
    with ThreadPoolExecutor(6) as ex:
        frames = dict(ex.map(lambda c: (c, sisejson_range(c, "20150101")), sample_codes))
    big = []
    for c, df in frames.items():
        if len(df) < 2:
            continue
        rr = df["Close"].pct_change()
        rr = rr[(df.index >= TEST_FROM)]
        bad = rr[(rr < -0.31) | (rr > 0.31)]
        # 연속 거래일 사이(거래정지 후 재개는 제외하기 위해 간격 5일 이하만)
        gaps = df.index.to_series().diff().dt.days.reindex(bad.index)
        bad = bad[gaps <= 5]
        for d, v in bad.items():
            big.append([c, str(d.date()), round(float(v), 3)])
    out["delisted_jumps_over_30pct"] = {"codes_checked": len(frames), "n": len(big), "list": big[:40],
                                        "sec": round(time.time() - t, 1)}
    out["adjusted_check"] = adj
    out["prev_run_sample"] = [(r["code"], r["name"], r["delist"], r["cat"], r.get("naver_sise", {}).get("rows"),
                               r.get("naver_sise", {}).get("first"), r.get("naver_sise", {}).get("last"),
                               r.get("naver_sise", {}).get("gap_days_to_delist"), r.get("naver_sise", {}).get("vol_pos"))
                              for r in prev.get("sample", [])]
    out["prev_run_delisting_list"] = prev.get("delisting_list")
    out["elapsed_sec"] = round(time.time() - t0, 1)
    with open(pj, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(a.out, "results.md"), "w", encoding="utf-8") as f:
        f.write("# R1 원자료 (2차)\n\n```\n" + json.dumps(out, ensure_ascii=False, indent=1, default=str)[:60000] + "\n```\n")

    nu = out["naver_universe"]
    notice("naver universe", f"ok={nu['ok_last_within_10d']}/{nu['n']} has_rows={nu['has_rows']} non_spac_ok={nu['non_spac_ok']} sec={nu['sec']} err={nu['errors']}")
    notice("naver by_year", json.dumps(nu["by_year"], default=str)[:900])
    notice("fdr delisting 2016", json.dumps(out["fdr_delisting_all_2016"]["by_year"], default=str) + " " + json.dumps(out["fdr_delisting_all_2016"]["by_market"], ensure_ascii=False))
    notice("kind 2016", json.dumps({k: v for k, v in out.get("kind_2016", {}).items() if k != "not_in_fdr_sample"}, default=str)[:900])
    notice("adjusted", json.dumps(adj, default=str)[:950])
    notice("jumps", json.dumps(out["delisted_jumps_over_30pct"], default=str)[:950])
    notice("krx", json.dumps({k: (v.get("status"), v.get("error", "")[:60], v.get("head", "")[:60]) for k, v in out.get("krx_direct", {}).items()}, ensure_ascii=False)[:950])
    notice("github alt", json.dumps({k: out.get("github_alt", {}).get(k) for k in ["search_marcap", "cache_data", "cache_listing"]}, ensure_ascii=False, default=str)[:950])
    notice("limits", json.dumps(lim, default=str)[:700] + f" elapsed={out['elapsed_sec']}")
    for t_, m in NOTICES:
        m = m.replace("%", "%25").replace("\r", "").replace("\n", " ")
        print(f"::notice title={t_}::{m}")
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
