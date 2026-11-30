"""팔로스루데이(FTD) 상태 — 기록용(매매 판단에 쓰지 않음, 2026-11-29 결정).

정의(2026-11-30 확인: Yahoo ^KS11·^KQ11 2015~2026에서 이전 분석의 전환일 75건과 모두 일치):
- 상승 추세 중 종가 고점을 따라가다가, 종가가 고점 대비 -8% 이하이면 '조정' 시작(그날 장중 저가를 조정 저점으로).
- 조정 중 장중 저가가 조정 저점보다 낮으면 새 저점: 반등 일수를 0으로 되돌린다.
- 저점 뒤 첫 종가 상승일이 1일째, 그 뒤로는 매일 1씩 센다.
- 4일째 이후 종가 +1.25% 이상이고 거래량이 전날보다 많으면 FTD → 상승 추세, 고점은 그날 종가부터 다시 센다.
"""
from __future__ import annotations

import pandas as pd

DRAWDOWN = 0.08
MIN_DAY = 4
MIN_GAIN = 0.0125
EVENTS_FROM = "2025-01-01"


def state(df: pd.DataFrame) -> dict:
    close = df["Close"].astype(float).values
    low_col = df["Low"].astype(float).values if "Low" in df.columns else close
    vol = df["Volume"].astype(float).values if "Volume" in df.columns else None
    dates = [str(d)[:10] for d in df.index]
    st = "open"
    peak = close[0]
    low_intraday = None
    day = 0
    last_ftd = None
    corr_start = None
    events = []
    for i in range(1, len(close)):
        c, pc = close[i], close[i - 1]
        if st == "open":
            peak = max(peak, c)
            if c <= peak * (1 - DRAWDOWN):
                st, low_intraday, day, corr_start = "closed", low_col[i], 0, dates[i]
                events.append((dates[i], "조정"))
            continue
        if low_col[i] < low_intraday:
            low_intraday, day = low_col[i], 0
            continue
        if day == 0:
            day = 1 if c > pc else 0
        else:
            day += 1
        vol_ok = True if vol is None else vol[i] > vol[i - 1]
        if day >= MIN_DAY and c / pc - 1 >= MIN_GAIN and vol_ok:
            st, peak, last_ftd = "open", c, dates[i]
            events.append((dates[i], "FTD"))
    return {"in_correction": st == "closed", "last_ftd": last_ftd, "correction_start": corr_start,
            "rally_day": day if st == "closed" else None, "volume_used": vol is not None, "as_of": dates[-1],
            "events": [f"{d} {e}" for d, e in events if d >= EVENTS_FROM]}
