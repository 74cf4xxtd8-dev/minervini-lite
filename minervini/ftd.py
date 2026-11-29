"""팔로스루데이(FTD) 상태 — 기록용(매매 판단에 쓰지 않음, 2026-11-29 결정).

정의(단순화): 종가가 직전 고점 대비 -8% 이하로 내려가면 '조정'. 조정 중 새 저점이 나오면 반등 일수를 0으로 되돌린다.
저점 뒤 첫 상승일을 1일째로 세고, 4일째 이후 종가 +1.25% 이상이면서 거래량이 전날보다 많으면 FTD.
FTD가 나오면 조정이 끝난 것으로 보고 고점을 다시 센다. 거래량 열이 없으면 거래량 조건은 빼고 표시한다.
"""
from __future__ import annotations

import pandas as pd

DRAWDOWN = 0.08
MIN_DAY = 4
MIN_GAIN = 0.0125


def state(df: pd.DataFrame) -> dict:
    close = df["Close"].astype(float).values
    vol = df["Volume"].astype(float).values if "Volume" in df.columns else None
    dates = [str(d)[:10] for d in df.index]
    peak = close[0]
    in_corr = False
    low = None
    day = 0
    last_ftd = None
    corr_start = None
    for i in range(1, len(close)):
        c, pc = close[i], close[i - 1]
        if not in_corr:
            peak = max(peak, c)
            if c <= peak * (1 - DRAWDOWN):
                in_corr, low, day, corr_start = True, c, 0, dates[i]
            continue
        if c < low:
            low, day = c, 0
            continue
        if day == 0:
            day = 1 if c > pc else 0
        else:
            day += 1
        vol_ok = True if vol is None else vol[i] > vol[i - 1]
        if day >= MIN_DAY and c / pc - 1 >= MIN_GAIN and vol_ok:
            in_corr, peak, last_ftd = False, c, dates[i]
    return {"in_correction": in_corr, "last_ftd": last_ftd, "correction_start": corr_start,
            "rally_day": day if in_corr else None, "volume_used": vol is not None, "as_of": dates[-1]}
