"""모의 계좌 재생. 백테스트 포트폴리오 규칙과 같다.

- 진입일·RS 순으로 후보를 본다. 그 전에, 진입일 이전에 청산된 포지션을 실현한다.
- 게이트가 닫혀 있으면(진입일 전날 종가 기준) 진입하지 않는다.
- 최대 20종목, 총 노출 ≤ 실현 자본. 크기: 기본 2.5%, 최근 청산 20건 승률 ≥40% 그리고 그 실현손익 합 > 0이면 10%.
- 장부 기록으로 대체한 거래(RecordedTrade)는 이미 산 것이므로 같은 날 후보보다 먼저, 기록된 금액 그대로 넣는다.
- 보유 중인 종목에 새 신호가 나오면(첫 돌파 조건상 20거래일 이후) 별도 포지션으로 한 번 더 산다. 백테스트와 같다.
  이를 막으면 A의 백테스트 연수익이 8.0% → 5.6%로 바뀌었다(진입 6건 차이). 크기 규칙이 경로에 민감하다는 뜻이므로
  포트폴리오 수치보다 거래당 성과를 더 믿을 만한 비교 기준으로 본다(2026-11-30 기록).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from minervini import config as K
from minervini.records import RecordedTrade
from minervini.trades import Trade


@dataclass
class Position:
    trade: Trade
    amount: float
    size: float
    pnl: float | None = None


@dataclass
class Result:
    positions: list[Position]
    equity_events: list[tuple[int, float]]   # (실현 시점 진입일 인덱스, 실현 자본) — 백테스트 대조용
    final_equity: float


def replay(cands: list[Trade], start_idx: int, capital: float = K.CAPITAL,
           allow_duplicates: bool = True) -> Result:
    cands = sorted((t for t in cands if t.entry_idx >= start_idx),
                   key=lambda t: (t.entry_idx, not isinstance(t, RecordedTrade), -(t.rs if t.rs == t.rs else -1)))
    eq = capital
    held: list[Position] = []
    taken: list[Position] = []
    closed: list[tuple[float, float]] = []
    events: list[tuple[int, float]] = []

    def realize(before_idx: int):
        nonlocal eq, held
        still = []
        for pos in held:
            t = pos.trade
            if t.status == "closed" and t.exit_idx < before_idx:
                pos.pnl = t.pnl(pos.amount)
                eq += pos.pnl
                closed.append((t.ret, pos.pnl))
                events.append((before_idx, eq))
            else:
                still.append(pos)
        held = still

    for t in cands:
        realize(t.entry_idx)
        if isinstance(t, RecordedTrade):
            pos = Position(t, t.amount, t.amount / eq)
            held.append(pos)
            taken.append(pos)
            continue
        if not t.gate:
            continue
        if len(held) >= K.MAX_POS:
            continue
        if not allow_duplicates and any(p.trade.code == t.code for p in held):
            continue
        last = closed[-K.WIN_N:]
        wr = float(np.mean([r > 0 for r, _ in last])) if len(last) >= K.WIN_N else 0.0
        cushion = sum(p for _, p in last) if last else 0.0
        size = K.SIZE_BIG if (wr >= K.WIN_RATE and cushion > 0) else K.SIZE_SMALL
        used = sum(p.amount for p in held)
        amt = min(eq * size, max(0.0, eq - used))
        if amt <= 0:
            continue
        pos = Position(t, amt, size)
        held.append(pos)
        taken.append(pos)
    # 끝까지 청산된 것 실현(열린 포지션은 그대로)
    for pos in held:
        if pos.trade.status == "closed":
            pos.pnl = pos.trade.pnl(pos.amount)
            eq += pos.pnl
    return Result(taken, events, eq)


def nav_series(res: Result, close: np.ndarray, code_index: dict, start_idx: int, n: int,
               capital: float = K.CAPITAL) -> list[dict]:
    """일별 평가: 기준금액 + 실현손익 + 보유 포지션 평가손익."""
    rows = []
    last_close: dict[str, float] = {}
    for d in range(start_idx, n):
        realized = 0.0
        unreal = 0.0
        exposure = 0.0
        n_open = 0
        for pos in res.positions:
            t = pos.trade
            if t.entry_idx > d:
                continue
            if t.status == "closed" and t.exit_idx <= d:
                realized += t.pnl(pos.amount)
                continue
            j = code_index.get(t.code)       # 일봉이 없는 종목(장부 기록으로 대체)은 열이 없다
            px = close[d, j] if j is not None else np.nan
            if np.isnan(px):
                px = last_close.get(t.code, t.entry_px)
            last_close[t.code] = px
            unreal += pos.amount * t.mark(px, d)
            exposure += pos.amount
            n_open += 1
        nav = capital + realized + unreal
        rows.append({"idx": d, "nav": nav, "realized": realized, "unrealized": unreal,
                     "n_open": n_open, "exposure": exposure / nav if nav else 0.0})
    return rows


def max_drawdown(values: list[float]) -> float:
    peak, mdd = -np.inf, 0.0
    for v in values:
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1)
    return mdd
