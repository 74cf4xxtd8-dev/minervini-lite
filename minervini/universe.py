"""매매 대상 종목(국내 보통주) 고르기.

백테스트(2016~2026)와 같은 기준을 쓴다:
- 시장: KOSPI, KOSDAQ(KOSDAQ GLOBAL 포함). KONEX 제외.
- 종목코드가 6자리이고 끝자리가 0 (우선주·신형 코드 제외).
- 이름에 스팩·ETF·ETN·리츠·우선주 표시가 있으면 제외.
"""
from __future__ import annotations

import re

import pandas as pd

MARKETS = {"KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"}
CODE_RE = re.compile(r"^\d{5}0$")
EXCLUDE_NAME_RE = re.compile(
    r"스팩|ETF|ETN|KODEX|TIGER|KBSTAR|ARIRANG|HANARO|KoAct|ACE |SOL |RISE |PLUS |TIME |리츠|우$|우B$|우C$|\(전환\)"
)


def common_stocks(listing: pd.DataFrame) -> pd.DataFrame:
    """FDR StockListing('KRX') 결과에서 보통주만 남긴다.

    필요한 열: Code, Name, Market. 반환은 같은 열을 가진 DataFrame(Code 기준 정렬).
    """
    need = {"Code", "Name", "Market"}
    missing = need - set(listing.columns)
    if missing:
        raise ValueError(f"listing에 열이 없음: {sorted(missing)}")
    df = listing[["Code", "Name", "Market"]].copy()
    df["Code"] = df["Code"].astype(str).str.zfill(6)
    df["Name"] = df["Name"].astype(str)
    keep = (
        df["Market"].isin(MARKETS)
        & df["Code"].str.match(CODE_RE)
        & ~df["Name"].str.contains(EXCLUDE_NAME_RE)
    )
    return df[keep].drop_duplicates("Code").sort_values("Code").reset_index(drop=True)
