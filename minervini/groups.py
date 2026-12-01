"""그룹(업종·자매 종목) 현황 — 기록용. 매수·매도 판단에는 쓰지 않는다.

배경: 저자는 '셋업 + 그룹액션 + 시장'이 모두 맞을 때만 산다고 한다. 2016~2026 시험(docs/strategy/group_action.md)에서
업종·자매 종목 기준 그룹 지표는 채택 기준(두 기간 모두 거래당 성과 개선)을 넘지 못했다. 그래서 규칙에 넣지 않고,
모의 운영 동안 매일 그룹 상태를 기록해 나중에 실제 체결과 대조한다.

정의(시험과 같다):
- 신고가: 종가가 직전 250거래일 고가의 최고치를 넘은 날. '최근 10일 신고가 종목' = 최근 10거래일에 한 번이라도 그랬던 종목.
- 유동성 종목: 20일 평균 거래대금 5억 원 이상, 주가 1,000원 이상.
- 업종: KRX 상장법인 업종(KIND 업종명). 유동성 종목이 5개 이상인 업종만 순위를 매긴다.
- 업종 순위: 최근 10일 신고가 종목 수가 많은 순(같으면 같은 순위).
- 돌파 순서: 최근 게이트가 열린 날부터 업종별로 신고가 누적 2건에 먼저 도달한 순서(저자의 '먼저 돌파하는 섹터').
- 자매 종목: 그날까지 직전 120거래일 일간 수익률 상관이 가장 높은 20종목.
- 과열 표시: 자매 20종목 중 6종목 이상이 최근 10일 신고가, 또는 업종 유동성 종목의 25% 이상이 최근 10일 신고가.
  시험에서 과열 그룹의 거래당 평균이 낮았다(A·C 모두, 두 기간 모두). 아직 규칙은 아니다.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from minervini import config as K
from minervini.indicators import Features, Panel

LOOKBACK = 10        # 최근 신고가를 보는 거래일 수
MIN_MEMBERS = 5      # 순위를 매길 업종의 최소 유동성 종목 수
TOP = 4              # 저자: 한 번에 다루는 주도 섹터 3~4개
ORDER_HITS = 2       # 돌파 순서: 게이트가 열린 뒤 업종 신고가 누적 건수
PEER_K = 20
PEER_WIN = 120
PEER_MIN_OBS = 100
CROWD_PEERS = 6
CROWD_FRAC = 0.25
UNCLASSIFIED = "(미분류)"


def new_high(p: Panel) -> pd.DataFrame:
    C = p.close.where(p.close > 0)
    prior = p.high.shift(1).rolling(250, min_periods=200).max()
    return C > prior


def liquid(f: Features) -> pd.DataFrame:
    return (f.turn20 >= K.MIN_TURNOVER20) & (f.close >= K.MIN_PRICE)


def _sector_array(codes: pd.Index, sectors: pd.Series | None) -> np.ndarray:
    if sectors is None or len(sectors) == 0:
        return np.array([None] * len(codes), dtype=object)
    return pd.Series(codes, index=codes).map(sectors).fillna(UNCLASSIFIED).values


def gate_cycle_start(gate_open: pd.Series) -> int | None:
    """마지막으로 게이트가 닫힘→열림으로 바뀐 날의 위치. 없으면 None."""
    g = gate_open.fillna(False).astype(bool).values
    starts = [i for i in range(len(g)) if g[i] and (i == 0 or not g[i - 1])]
    return starts[-1] if starts else None


def sector_board(p: Panel, f: Features, sectors: pd.Series | None, day: int = -1) -> pd.DataFrame:
    """day 기준 업종 현황 표. 열: sector, members, nh10, frac, setups, rel20, rank, order."""
    if sectors is None or len(sectors) == 0:   # 업종 정보가 없으면 순위를 매기지 않는다(자매 종목 표시는 계속)
        return pd.DataFrame(columns=["sector", "members", "nh10", "setups", "rel20", "frac", "rank", "order"])
    n = len(p.dates)
    d = day % n
    sec = _sector_array(p.codes, sectors)
    nh = new_high(p)
    liq = liquid(f)
    recent = nh.astype(float).rolling(LOOKBACK, min_periods=1).max().fillna(0) > 0
    lq = liq.iloc[d].values
    df = pd.DataFrame({
        "sector": sec,
        "member": lq,
        "nh10": recent.iloc[d].values & lq,
        "setup": f.setup_c.iloc[d].values,
        "r20": (f.close.iloc[d] / f.close.iloc[max(0, d - 20)] - 1).values,
    })
    mkt20 = float(np.nanmedian(df.loc[df.member, "r20"])) if df.member.any() else np.nan
    g = df[df.member].groupby("sector")
    out = pd.DataFrame({"members": g.size(), "nh10": g.nh10.sum(), "setups": g.setup.sum(),
                        "rel20": g.r20.median() - mkt20})
    out["frac"] = out.nh10 / out.members
    ranked = (out.members >= MIN_MEMBERS) & (out.index != UNCLASSIFIED)   # 미분류 묶음은 그룹이 아니다
    out["rank"] = np.nan
    out.loc[ranked, "rank"] = out.loc[ranked, "nh10"].rank(ascending=False, method="min")
    out.loc[ranked & (out.nh10 == 0), "rank"] = np.nan   # 신고가가 하나도 없으면 순위 없음

    # 게이트가 열린 뒤 업종 돌파 순서
    out["order"] = np.nan
    s = gate_cycle_start(f.gate_open.iloc[: d + 1])
    if s is not None:
        hits = (nh.iloc[s: d + 1] & liq.iloc[s: d + 1]).astype(int)
        cum = hits.T.groupby(sec).sum().T.cumsum()
        reached = cum.ge(ORDER_HITS)
        first = {k: int(reached.index.get_loc(reached.index[reached[k]][0]))
                 for k in reached.columns if reached[k].any()}
        days = pd.Series(first, dtype=float).drop(UNCLASSIFIED, errors="ignore")
        order = days.rank(method="min")
        out["order"] = order.reindex(out.index)
    out.index.name = "sector"
    return out.reset_index().sort_values(["rank", "nh10"], ascending=[True, False], na_position="last") \
        .reset_index(drop=True)


def peer_new_highs(p: Panel, js: list[int], day: int = -1) -> dict[int, float]:
    """종목 위치 js 각각의 자매 20종목 중 최근 10일 신고가 종목 수. 계산 불가면 NaN."""
    if not js:
        return {}
    n = len(p.dates)
    d = day % n
    C = p.close.where(p.close > 0)
    R = C.pct_change().values[max(1, d - PEER_WIN + 1): d + 1]
    if R.shape[0] < PEER_MIN_OBS:
        return {j: np.nan for j in js}
    obs = (~np.isnan(R)).sum(0)
    ok = obs >= PEER_MIN_OBS
    mu = np.where(np.isnan(R), 0, R).sum(0) / np.maximum(obs, 1)
    Z = np.where(np.isnan(R), 0, R - mu)
    sd = np.sqrt((Z ** 2).sum(0))
    sd[sd == 0] = np.inf
    Z = Z / sd
    recent = (new_high(p).astype(float).rolling(LOOKBACK, min_periods=1).max().fillna(0) > 0).values[d]
    out = {}
    for j in js:
        if not ok[j]:
            out[j] = np.nan
            continue
        c = Z[:, j] @ Z
        c[~ok] = -9
        c[j] = -9
        peers = np.argpartition(-c, PEER_K)[:PEER_K]
        out[j] = float(recent[peers].sum())
    return out


def tag_codes(p: Panel, f: Features, sectors: pd.Series | None, board: pd.DataFrame, codes: list[str],
              day: int = -1) -> dict[str, dict]:
    """종목별 그룹 표시: 업종, 업종 순위·돌파 순서·신고가 비율, 자매 신고가 수, 과열 여부."""
    ix = {c: k for k, c in enumerate(p.codes)}
    js = [ix[c] for c in codes if c in ix]
    peers = peer_new_highs(p, js, day)
    sec = _sector_array(p.codes, sectors)
    b = board.set_index("sector")
    out = {}
    for c in codes:
        if c not in ix:
            continue
        j = ix[c]
        s = sec[j]
        row = b.loc[s] if s in b.index else None
        frac = float(row["frac"]) if row is not None and row["members"] >= MIN_MEMBERS and s != UNCLASSIFIED else np.nan
        pk = peers.get(j, np.nan)
        out[c] = {
            "sector": s,
            "sector_rank": None if row is None or pd.isna(row["rank"]) else int(row["rank"]),
            "sector_order": None if row is None or pd.isna(row["order"]) else int(row["order"]),
            "sector_frac": None if np.isnan(frac) else round(frac, 4),
            "peer_nh10": None if np.isnan(pk) else int(pk),
            "crowded": bool((not np.isnan(pk) and pk >= CROWD_PEERS) or (not np.isnan(frac) and frac >= CROWD_FRAC)),
        }
    return out


def append_csv(path, rows: list[dict], cols: list[str], as_of: str):
    """날짜별 기록을 누적한다. 같은 날짜를 다시 계산하면 그 날짜 줄만 바꾼다."""
    new = pd.DataFrame(rows, columns=cols)
    new = new.astype(object).where(new.notna(), "").astype(str)
    if path.exists():
        old = pd.read_csv(path, dtype=str)
        old = old[old["date"] != as_of]
        new = pd.concat([old.fillna(""), new], ignore_index=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    new.sort_values(["date"], kind="stable").to_csv(path, index=False)
