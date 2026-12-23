import pandas as pd

from minervini.universe import common_stocks


def keep(rows):
    return set(common_stocks(pd.DataFrame(rows, columns=["Code", "Name", "Market"]))["Name"])


def test_common_stock_names_that_look_like_reit_or_preferred_are_kept():
    rows = [("138040", "메리츠금융지주", "KOSPI"), ("369370", "블리츠웨이엔터테인먼트", "KOSDAQ"),
            ("458650", "성우", "KOSDAQ"), ("294090", "이오플로우", "KOSDAQ"), ("159910", "에코글로우", "KOSDAQ"),
            ("008560", "메리츠증권", "KOSPI"), ("000060", "메리츠화재", "KOSPI"), ("115960", "연우", "KOSDAQ"), ("206400", "아인스팩씨엔에스", "KOSDAQ")]
    assert keep(rows) == {r[1] for r in rows}


def test_reits_spacs_and_preferred_are_still_dropped():
    rows = [("330590", "롯데리츠", "KOSPI"), ("088260", "이리츠코크렙", "KOSPI"), ("357120", "코람코라이프인프라리츠", "KOSPI"),
            ("005935", "삼성전자우", "KOSPI"), ("00680K", "미래에셋증권2우B", "KOSPI"), ("005387", "현대차2우B", "KOSPI"),
            ("450050", "하나26호스팩", "KOSDAQ"), ("353490", "미래에셋대우스팩 5호", "KOSDAQ"),
            ("000010", "롯데리츠 ", "KOSPI"), ("000020", "가나리츠1호", "KOSPI"), ("000030", "가나리츠(관리)", "KOSPI"),
            ("000040", "가나2우", "KOSPI"), ("005930", "삼성전자", "KOSPI")]
    assert keep(rows) == {"삼성전자"}
