"""데이터 수집: 상장목록, 지수, 종목 일봉 (FinanceDataReader).

FDR 0.9.110 기준 출처:
- 상장목록: raw.githubusercontent.com/FinanceData/fdr_krx_data_cache (GitHub 캐시). 그날 파일이 아직 없으면 최근 파일
- 국내 종목 일봉: 네이버(fchart.stock.naver.com)
- KS11·KQ11 지수: GitHub 캐시
- 업종(그룹 기록용): StockListing('KRX-DESC')
"""
from __future__ import annotations

import datetime as dt
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

import pandas as pd

PRICE_COLS = ["Open", "High", "Low", "Close", "Volume"]


def _fdr():
    import FinanceDataReader as fdr  # 지연 import: 테스트에서 가짜로 바꿔 끼우기 쉽게

    return fdr


CACHE_URL = ("https://raw.githubusercontent.com/FinanceData/fdr_krx_data_cache/refs/heads/master/"
             "data/listing/{kind}/{date}.csv")
CACHE_DAYS_BACK = 7


def _today_kst() -> dt.date:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).date()


def cached_listing(kind: str, today: dt.date | None = None, days_back: int = CACHE_DAYS_BACK,
                   read_csv=pd.read_csv) -> pd.DataFrame:
    """FDR가 쓰는 GitHub 캐시 목록을 오늘부터 거슬러 올라가며 읽는다. kind: 'krx'(상장목록) | 'desc'(업종 등).

    FDR는 KRX의 최근 영업일 날짜로 캐시 파일을 찾는데, 캐시는 하루 2~3번 불규칙하게 올라온다(12/2는 저녁까지 미갱신).
    그날 파일이 아직 없으면 FDR가 404로 실패하므로, 가장 최근 파일을 쓴다. 상장목록은 하루 사이 거의 바뀌지 않는다.
    """
    today = today or _today_kst()
    last = None
    for k in range(days_back + 1):
        d = (today - dt.timedelta(days=k)).isoformat()
        try:
            df = read_csv(CACHE_URL.format(kind=kind, date=d),
                          dtype={"Code": str, "Dept": str, "ChangeCode": str, "MarketId": str})
        except Exception as e:  # 404(아직 없음) 등
            last = e
            continue
        df.attrs["listing_date"] = d
        return df
    raise RuntimeError(f"최근 {days_back}일 안에 캐시 목록({kind})이 없음") from last


def listing(today: dt.date | None = None, read_csv=pd.read_csv) -> pd.DataFrame:
    """상장목록. FDR(오늘 캐시) → 실패하면 최근 캐시 목록. 대체했으면 attrs['fallback']에 사유를 남긴다."""
    try:
        return _fdr().StockListing("KRX")
    except Exception as e:
        df = cached_listing("krx", today, read_csv=read_csv)
        df.attrs["fallback"] = f"FDR 목록 실패({type(e).__name__}) → {df.attrs['listing_date']} 목록 사용"
        return df


def pick_sector_column(df: pd.DataFrame) -> str:
    """업종명 열 고르기. FDR 판마다 열 이름·뜻이 다르다(예: Sector가 코스닥 소속부일 때가 있음).

    업종(KSIC 중분류 수준)은 종류가 수십~수백 개다. 소속부(10개 미만)나 주요제품(자유 서술, 수천 개)은 거른다.
    """
    for col in ["Industry", "Sector", "업종", "업종명"]:
        if col in df.columns:
            v = df[col].dropna().astype(str).str.strip()
            v = v[v != ""]
            k = v.nunique()
            if 30 <= k <= 400 and len(v) >= 0.5 * len(df):
                return col
    raise ValueError(f"업종 열을 찾지 못함: {[(c, int(df[c].nunique())) for c in df.columns][:14]}")


def sectors() -> pd.Series:
    """종목코드 → 업종명(KRX 상장법인 목록 'KRX-DESC'). 그룹 기록용.

    실패하면 예외를 그대로 올린다. 호출하는 쪽(daily)이 잡아서 업종 기록만 비우고 배치는 계속한다.
    """
    try:
        df = _fdr().StockListing("KRX-DESC")
    except Exception:
        df = cached_listing("desc")
    if "Code" not in df.columns:
        raise ValueError(f"KRX-DESC에 Code 열이 없음: {list(df.columns)[:12]}")
    col = pick_sector_column(df)
    s = df[["Code", col]].dropna()
    s = s.assign(Code=s["Code"].astype(str).str.zfill(6), v=s[col].astype(str).str.strip())
    s = s[s["v"] != ""].drop_duplicates("Code")
    return pd.Series(s["v"].values, index=s["Code"].values, name=f"sector:{col}")


def index_daily(symbol: str, start: str) -> pd.DataFrame:
    return _fdr().DataReader(symbol, start)


def stock_daily(code: str, start: str, end: str | None = None) -> pd.DataFrame:
    df = _fdr().DataReader(code, start, end)
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=PRICE_COLS)
    missing = [c for c in PRICE_COLS if c not in df.columns]
    if missing:
        raise ValueError(f"{code}: 일봉에 열이 없음 {missing}")
    return df[PRICE_COLS]


@dataclass
class FetchResult:
    frames: dict[str, pd.DataFrame] = field(default_factory=dict)
    failed: dict[str, str] = field(default_factory=dict)
    seconds: float = 0.0


def fetch_many(codes: list[str], start: str, end: str | None = None,
               workers: int = 4, retries: int = 2, pause: float = 0.05,
               fetch=stock_daily) -> FetchResult:
    """여러 종목 일봉을 받는다. 실패는 멈추지 않고 failed에 모은다."""

    def one(code: str):
        last = ""
        for attempt in range(retries + 1):
            try:
                df = fetch(code, start, end)
                time.sleep(pause)
                return code, df, None
            except Exception as e:  # 네트워크 오류 등
                last = f"{type(e).__name__}: {e}"
                time.sleep(1.0 * (attempt + 1))
        return code, None, last

    res = FetchResult()
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(one, c) for c in codes]
        for f in as_completed(futs):
            code, df, err = f.result()
            if err is None:
                res.frames[code] = df
            else:
                res.failed[code] = err
    res.seconds = time.time() - t0
    return res


def to_long(frames: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """{code: 일봉} → date, code, open, high, low, close, volume 긴 표."""
    parts = []
    for code, df in frames.items():
        if df is None or len(df) == 0:
            continue
        d = df[PRICE_COLS].copy()
        d.index = pd.to_datetime(d.index)
        d = d.rename(columns=str.lower)
        d.insert(0, "code", code)
        d.insert(0, "date", d.index.strftime("%Y-%m-%d"))
        parts.append(d.reset_index(drop=True))
    if not parts:
        return pd.DataFrame(columns=["date", "code", "open", "high", "low", "close", "volume"])
    out = pd.concat(parts, ignore_index=True)
    return out.sort_values(["date", "code"]).reset_index(drop=True)
