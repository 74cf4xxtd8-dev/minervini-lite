"""데이터 수집: 상장목록, 지수, 종목 일봉 (FinanceDataReader).

FDR 0.9.110 기준 출처:
- 상장목록: raw.githubusercontent.com/FinanceData/fdr_krx_data_cache (GitHub 캐시)
- 국내 종목 일봉: 네이버(fchart.stock.naver.com)
- KS11·KQ11 지수: GitHub 캐시
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

import pandas as pd

PRICE_COLS = ["Open", "High", "Low", "Close", "Volume"]


def _fdr():
    import FinanceDataReader as fdr  # 지연 import: 테스트에서 가짜로 바꿔 끼우기 쉽게

    return fdr


def listing() -> pd.DataFrame:
    return _fdr().StockListing("KRX")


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
