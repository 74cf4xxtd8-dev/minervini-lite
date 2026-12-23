"""매매 대상 종목(국내 보통주) 고르기.

백테스트(2016~2026)와 같은 기준을 쓴다:
- 시장: KOSPI, KOSDAQ(KOSDAQ GLOBAL 포함). KONEX 제외.
- 종목코드가 6자리이고 끝자리가 0 (우선주·신형 코드 제외).
- 이름에 ETF·ETN 표시가 있거나, 스팩·리츠·우선주 꼴이면 제외. 이름 가운데 우연히 들어간 글자로 보통주를 빼지 않는다:
  '스팩'은 이름 끝(뒤에 'N호'까지)만(아인스팩씨엔에스는 보통주), '리츠'는 뒤에 한글이 없을 때만(메리츠금융지주·블리츠웨이는 보통주),
  '우'는 앞이 숫자이거나 뒤가 B·C일 때만(성우·이오플로우는 보통주. 나머지 우선주는 코드 끝자리에서 빠진다).
"""
from __future__ import annotations

import re

import pandas as pd

MARKETS = {"KOSPI", "KOSDAQ", "KOSDAQ GLOBAL"}
CODE_RE = re.compile(r"^\d{5}0$")
EXCLUDE_NAME_RE = re.compile(
    r"스팩(\s?\d+호)?$|ETF|ETN|KODEX|TIGER|KBSTAR|ARIRANG|HANARO|KoAct|ACE |SOL |RISE |PLUS |TIME |리츠(?![가-힣])|이리츠코크렙|\d우$|우B$|우C$|\(전환\)"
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
    df["Name"] = df["Name"].astype(str).str.strip()
    keep = (
        df["Market"].isin(MARKETS)
        & df["Code"].str.match(CODE_RE)
        & ~df["Name"].map(lambda s: bool(EXCLUDE_NAME_RE.search(s)))
    )
    return df[keep].drop_duplicates("Code").sort_values("Code").reset_index(drop=True)
