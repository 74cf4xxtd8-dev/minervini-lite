"""후보 거래 만들기와 거래 경로(청산) 계산. 백테스트 v2·r2와 같은 규칙.

청산(공통): 손절 -8% → +12%에서 절반 익절 후 본전 스톱 → 절반 뒤 종가가 50일선 아래면 나머지 청산 → 최대 120거래일.
같은 날에는 손절 → 절반 익절 → 50일선 순서로 본다.
거래정지일(거래량 0)에는 체결도 판정도 하지 않는다. 120일 한도가 정지 중에 차면 재개 첫날 시가에 판다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from minervini import config as K
from minervini.indicators import Features, Panel


@dataclass
class Trade:
    account: str
    code: str
    signal_idx: int
    entry_idx: int
    entry_px: float
    rs: float
    gate: bool                      # 진입일 전날 종가 기준 게이트
    status: str = "open"            # open | closed
    exit_idx: int | None = None
    exit_px: float | None = None
    reason: str = ""                # stop | breakeven | ma50 | time | entry_day_stop | delist
    half_idx: int | None = None
    r1: float | None = None         # 절반 익절 수익률
    stop: float = 0.0
    last_idx: int = 0               # 마지막으로 본 거래일

    @property
    def gross(self) -> float | None:
        if self.status != "closed":
            return None
        r2 = self.exit_px / self.entry_px - 1
        return 0.5 * self.r1 + 0.5 * r2 if self.half_idx is not None else r2

    @property
    def ret(self) -> float | None:
        g = self.gross
        return None if g is None else g - K.COST

    def pnl(self, amount: float) -> float:
        """청산된 거래의 실현손익."""
        return amount * self.ret

    def mark(self, close_px: float, day_idx: int) -> float:
        """day_idx 종가 기준 평가 수익률(비용 포함)."""
        r2 = close_px / self.entry_px - 1
        if self.half_idx is not None and self.half_idx <= day_idx:
            return 0.5 * self.r1 + 0.5 * r2 - K.COST
        return r2 - K.COST


@dataclass
class Arrays:
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    m50: np.ndarray
    n: int = field(init=False)

    def __post_init__(self):
        self.n = self.c.shape[0]


def arrays(p: Panel, f: Features) -> Arrays:
    """체결 판정용 배열. 거래정지일(거래량 0)은 비운다: 네이버 일봉은 그날 시가·고가·저가를 0으로 주는 일이 많다."""
    traded = p.volume.values.astype(float) > 0          # 빈 값(NaN)도 거래 없음
    m = lambda df: np.where(traded, df.values.astype(float), np.nan)
    return Arrays(o=m(p.open), h=m(p.high), l=m(p.low), c=m(f.close), m50=f.ma50.values.astype(float))


def _run_exits(a: Arrays, j: int, t: Trade, first_q: int, close_at_end: bool) -> Trade:
    E = t.entry_px
    max_q = t.entry_idx + K.MAX_HOLD
    last = None
    half = t.half_idx is not None
    for q in range(first_q, a.n):
        cq = a.c[q, j]
        if np.isnan(cq):
            continue
        oq = a.o[q, j] if a.o[q, j] > 0 else cq
        if q > max_q:                    # 한도 날에 거래가 없었다 → 재개 첫날 시가
            t.status, t.exit_idx, t.exit_px, t.reason, t.last_idx = "closed", q, oq, "time", q
            return t
        if a.l[q, j] <= t.stop:
            t.status, t.exit_idx, t.exit_px = "closed", q, min(oq, t.stop)
            t.reason = "breakeven" if half else "stop"
            t.last_idx = q
            return t
        if not half and a.h[q, j] >= E * (1 + K.TAKE_HALF):
            half = True
            t.half_idx, t.r1 = q, max(oq, E * (1 + K.TAKE_HALF)) / E - 1
            t.stop = max(t.stop, E)
        if half and cq < a.m50[q, j]:
            t.status, t.exit_idx, t.exit_px, t.reason, t.last_idx = "closed", q, cq, "ma50", q
            return t
        last = q
        if q == max_q:
            break
    if last is not None:
        t.last_idx = last
    reached_time = last == max_q
    if (reached_time or close_at_end) and last is not None:
        t.status, t.exit_idx, t.exit_px = "closed", last, a.c[last, j]
        t.reason = "time" if reached_time else "data_end"
    return t


def path_a(a: Arrays, j: int, code: str, i: int, rs: float, gate: bool, close_at_end=False) -> Trade:
    E = a.c[i, j]
    t = Trade("A", code, i, i, E, rs, gate, stop=E * (1 - K.STOP), last_idx=i)
    return _run_exits(a, j, t, i + 1, close_at_end)


def path_c(a: Arrays, j: int, code: str, t_idx: int, pivot: float, rs: float, gate: bool,
           close_at_end=False) -> Trade | None:
    """t_idx 종가에 셋업 → t_idx+1에 피봇 돌파 시 체결. 체결 안 되면 None."""
    k = t_idx + 1
    if k >= a.n:
        return None
    op, ck = a.o[k, j], a.c[k, j]
    if not (op > 0) or np.isnan(ck) or a.h[k, j] < pivot:
        return None
    if op > pivot * (1 + K.GAP_LIMIT):
        return None                      # 갭으로 피봇 위에서 시작 → 미체결
    E = max(op, pivot)
    t = Trade("C", code, t_idx, k, E, rs, gate, stop=E * (1 - K.STOP), last_idx=k)
    # 체결 당일: 체결 이후 순서를 모르므로 익절은 고가, 손절은 종가로만 판정
    if a.h[k, j] >= E * (1 + K.TAKE_HALF):
        t.half_idx, t.r1, t.stop = k, K.TAKE_HALF, E
    if ck <= t.stop and t.half_idx is None:
        t.status, t.exit_idx, t.exit_px, t.reason = "closed", k, ck, "entry_day_stop"
        return t
    return _run_exits(a, j, t, k + 1, close_at_end)


def candidates_a(p: Panel, f: Features, a: Arrays, start_idx: int, close_at_end=False) -> list[Trade]:
    first = f.first_a.values
    rs = f.rs.values
    gate_prev = f.gate_open.shift(1, fill_value=False).values.astype(bool)
    codes = p.codes
    out = []
    for i in range(max(start_idx, 1), a.n):
        for j in np.where(first[i])[0]:
            out.append(path_a(a, j, codes[j], i, float(rs[i, j]), bool(gate_prev[i]), close_at_end))
    return out


def c_orders(f: Features, t_idx: int) -> list[tuple[int, float, float]]:
    """t_idx 종가 기준 다음 날 주문 대상: (열 번호, 피봇, RS) RS 순 최대 ORDER_CAP건."""
    js = np.where(f.setup_c.values[t_idx])[0]
    if len(js) == 0:
        return []
    rs = f.rs.values[t_idx, js]
    order = np.argsort(-np.nan_to_num(rs, nan=-1), kind="stable")
    js = js[order][: K.ORDER_CAP]
    piv = f.pivot.values[t_idx]
    rsv = f.rs.values[t_idx]
    return [(int(j), float(piv[j]), float(rsv[j])) for j in js]


def candidates_c(p: Panel, f: Features, a: Arrays, close_at_end=False) -> list[Trade]:
    """데이터 시작부터 생성한다(같은 종목 재진입 차단 상태를 고정하기 위해)."""
    gate = f.gate_open.values.astype(bool)
    codes = p.codes
    nxt = np.zeros(len(codes), dtype=np.int64)
    out = []
    for t_idx in range(0, a.n - 1):
        k = t_idx + 1
        for j, piv, rs in c_orders(f, t_idx):
            if k < nxt[j]:
                continue
            tr = path_c(a, j, codes[j], t_idx, piv, rs, bool(gate[t_idx]), close_at_end)
            if tr is None:
                continue
            nxt[j] = tr.exit_idx + 1 if tr.status == "closed" else a.n + 10**6
            out.append(tr)
    return out
