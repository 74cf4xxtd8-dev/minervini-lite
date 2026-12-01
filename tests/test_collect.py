import pandas as pd
import pytest

from minervini import collect
from minervini.universe import common_stocks


def test_common_stocks_filter():
    lst = pd.DataFrame({
        "Code": ["005930", "005935", "123450", "069500", "900110", "001230", "432320", "350520"],
        "Name": ["삼성전자", "삼성전자우", "테스트", "KODEX 200", "중국기업", "동국홀딩스", "스팩1호", "이지스레지던스리츠"],
        "Market": ["KOSPI", "KOSPI", "KOSDAQ", "KOSPI", "KOSDAQ GLOBAL", "KONEX", "KOSDAQ", "KOSPI"],
    })
    got = common_stocks(lst)["Code"].tolist()
    assert got == ["005930", "123450", "900110"]


def test_common_stocks_requires_columns():
    with pytest.raises(ValueError):
        common_stocks(pd.DataFrame({"Code": ["005930"]}))


def _fake_daily(code, start, end=None):
    if code == "BAD":
        raise ConnectionError("boom")
    idx = pd.to_datetime(["2026-11-26", "2026-11-27"])
    return pd.DataFrame({"Open": [1, 2], "High": [2, 3], "Low": [0.5, 1], "Close": [1.5, 2.5],
                         "Volume": [10, 20], "Change": [0, 0.1]}, index=idx)


def test_fetch_many_collects_failures_without_stopping():
    r = collect.fetch_many(["000010", "BAD", "000020"], "2026-01-01", workers=2,
                           retries=1, pause=0, fetch=_fake_daily)
    assert set(r.frames) == {"000010", "000020"}
    assert "BAD" in r.failed


def test_to_long_shape():
    frames = {"000020": _fake_daily("000020", ""), "000010": _fake_daily("000010", "")}
    long = collect.to_long({k: v[collect.PRICE_COLS] for k, v in frames.items()})
    assert list(long.columns) == ["date", "code", "open", "high", "low", "close", "volume"]
    assert long.iloc[0].tolist()[:2] == ["2026-11-26", "000010"]
    assert len(long) == 4


def test_pick_sector_column_skips_divisions_and_free_text():
    import pandas as pd
    import pytest
    from minervini.collect import pick_sector_column
    n = 600
    df = pd.DataFrame({
        "Code": [f"{i:06d}" for i in range(n)],
        "Sector": [["우량기업부", "벤처기업부", "중견기업부", ""][i % 4] for i in range(n)],   # 소속부
        "Industry": [f"업종{i % 120}" for i in range(n)],                                    # 업종
    })
    assert pick_sector_column(df) == "Industry"
    df2 = df.drop(columns="Industry").assign(Sector=[f"업종{i % 80}" for i in range(n)])
    assert pick_sector_column(df2) == "Sector"
    with pytest.raises(ValueError):
        pick_sector_column(df.drop(columns="Industry"))
