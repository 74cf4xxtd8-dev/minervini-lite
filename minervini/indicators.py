"""지표·시장 게이트·신호. 백테스트(2016~2026) 코드와 같은 정의를 쓴다.

입력은 날짜×종목 넓은 표(Open, High, Low, Close, Volume). 날짜는 오름차순.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from minervini import config as K


@dataclass
class Panel:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame

    @property
    def dates(self) -> pd.Index:
        return self.close.index

    @property
    def codes(self) -> pd.Index:
        return self.close.columns


@dataclass
class Features:
    close: pd.DataFrame
    ma20: pd.DataFrame
    ma50: pd.DataFrame
    ma200: pd.DataFrame
    turn20: pd.DataFrame
    rs: pd.DataFrame
    pivot: pd.DataFrame        # 오늘까지 250일 최고가(다음 날 C의 피봇)
    first_a: pd.DataFrame      # A 신호(첫 돌파)
    setup_c: pd.DataFrame      # C 셋업(다음 날 주문 대상)
    breadth: pd.Series
    nh_pct: pd.Series
    gate_open: pd.Series       # 해당일 종가 기준 게이트


def _bool_recent(df: pd.DataFrame, n: int, include_today: bool) -> pd.DataFrame:
    x = df.astype(float)
    if not include_today:
        x = x.shift(1)
    return x.rolling(n, min_periods=1).max().fillna(0) > 0


def compute(p: Panel) -> Features:
    C = p.close.where(p.close > 0)
    H, V = p.high, p.volume
    turn20 = (C * V).rolling(20, min_periods=15).mean()
    ma20 = C.rolling(20, min_periods=15).mean()
    ma50 = C.rolling(50, min_periods=40).mean()
    ma200 = C.rolling(200, min_periods=150).mean()
    prior_high = H.shift(1).rolling(250, min_periods=200).max()
    v50 = V.shift(1).rolling(50, min_periods=40).mean()
    trend = (C > ma50) & (ma50 > ma200)
    liquid = (turn20 >= K.MIN_TURNOVER20) & (C >= K.MIN_PRICE)

    raw_a = (C > prior_high) & (V >= K.VOL_MULT * v50) & (C >= C.shift(1) * (1 + K.MIN_DAY_GAIN)) & liquid & trend
    first_a = raw_a & ~_bool_recent(raw_a, K.FIRST_LOOKBACK, include_today=False)

    pivot = H.rolling(250, min_periods=200).max()
    new_high_close = C > prior_high
    setup_c = (C < pivot) & (C >= pivot * (1 - K.SETUP_BAND)) & liquid & trend \
        & ~_bool_recent(new_high_close, K.FIRST_LOOKBACK, include_today=True)

    raw_rs = 2 * (C / C.shift(63) - 1) + (C / C.shift(126) - 1) + (C / C.shift(252) - 1)
    rs = raw_rs.rank(axis=1, pct=True) * 100

    valid = C.notna() & ma20.notna()
    breadth = ((C >= ma20) & valid).sum(axis=1) / valid.sum(axis=1).replace(0, np.nan)
    nh = C >= C.rolling(252, min_periods=50).max()
    lead = rs >= 80
    nh_pct = (nh & lead).sum(axis=1) / lead.sum(axis=1).replace(0, np.nan) * 100
    gate_open = (nh_pct >= K.GATE_NH_PCT) & (breadth >= K.GATE_BREADTH)

    return Features(close=C, ma20=ma20, ma50=ma50, ma200=ma200, turn20=turn20, rs=rs, pivot=pivot,
                    first_a=first_a, setup_c=setup_c, breadth=breadth, nh_pct=nh_pct, gate_open=gate_open)
