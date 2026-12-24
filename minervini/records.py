"""이전 장부와 이어 붙이기: 거래가 장부에서 말없이 사라지지 않게 한다(docs/decisions/2026-12-24-ledger-missing-trades.md).

배치는 매번 처음부터 다시 계산하므로, 일봉이 없는 종목의 거래는 그대로 두면 없던 일이 된다. 여기서 막는다.
- 한 번이라도 대상이던 종목은 목록에서 빠져도 일봉을 계속 받아 RS·게이트 계산에 남긴다(ledger/universe.csv에 기억).
  빠진 뒤에는 새로 진입하지 않는다.
- 상장폐지로 일봉이 끝난 보유 거래는 마지막 거래일 종가로 닫는다. 날짜는 폐지를 알게 된 첫 거래일이고,
  한 번 적은 폐지 청산은 다시 바꾸지 않는다.
- 일봉이 없어 다시 계산할 수 없는 거래는 마지막 장부 기록을 그대로 쓴다(RecordedTrade).
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from minervini import config as K
from minervini.indicators import Features, Panel
from minervini.trades import Trade

UNIVERSE_FILE = "universe.csv"      # code, name, left_after(목록에 있던 마지막 처리일. 지금 대상이면 빈칸), gaps(빠졌다 돌아온 기간)
MIN_BARS_BEFORE_ENTRY = 200         # 신호는 250일 고가(최소 200일치)가 있어야 난다. 진입 전 일봉이 이보다 적으면 잘려 온 것
ACCOUNTS = tuple(K.ACCOUNTS)


@dataclass
class RecordedTrade(Trade):
    """다시 계산할 수 없어 장부 기록을 그대로 쓰는 거래. 열려 있으면 마지막 평가 수익률로 고정한다."""
    amount: float = 0.0
    rec_ret: float = 0.0
    rec_pnl: float | None = None

    @property
    def ret(self) -> float | None:
        return self.rec_ret if self.status == "closed" else None

    def pnl(self, amount: float) -> float:
        return self.rec_pnl

    def mark(self, close_px: float, day_idx: int) -> float:
        return self.rec_ret

    @property
    def last_px(self) -> float:
        """기록된 평가 수익률에서 거꾸로 구한 마지막 가격(표시용). 절반 익절 가격은 장부에 없어 +12%로 본다."""
        g = self.rec_ret + K.COST
        return self.entry_px * (1 + (2 * g - self.r1 if self.half_idx is not None else g))


# ---------- 읽기·쓰기 ----------
def read_trades(ledger: Path) -> dict[str, list[dict]]:
    out = {}
    for acc in ACCOUNTS:
        f = ledger / acc / "trades.csv"
        out[acc] = pd.read_csv(f, dtype=str, keep_default_na=False).to_dict("records") if f.exists() else []
    return out


def truncated(frame: pd.DataFrame, rows: list[dict]) -> bool:
    """장부에 있는 거래의 신호를 만들 수 없을 만큼 앞부분이 잘린 일봉인가."""
    days = pd.to_datetime(frame.index).strftime("%Y-%m-%d")
    return any((days < r["entry_date"]).sum() < MIN_BARS_BEFORE_ENTRY for r in rows)


def read_universe(ledger: Path) -> dict[str, tuple[str, str]]:
    f = ledger / UNIVERSE_FILE
    if not f.exists():
        return {}
    d = pd.read_csv(f, dtype=str, keep_default_na=False)
    return {c: (n, x) for c, n, x in zip(d["code"], d["name"], d["left_after"])}


def read_gaps(ledger: Path) -> dict[str, list[tuple[str, str]]]:
    """목록에서 빠졌다 돌아온 기간: {종목: [(빠지기 전 마지막 처리일, 돌아온 날)]}. 그 사이 신호는 돌아온 뒤에도 쓰지 않는다."""
    f = ledger / UNIVERSE_FILE
    if not f.exists():
        return {}
    d = pd.read_csv(f, dtype=str, keep_default_na=False)
    return {c: [tuple(x.split("~")) for x in g.split(";")] for c, g in zip(d["code"], d["gaps"]) if g}


def write_universe(ledger: Path, names: dict[str, str], left: dict[str, str], gaps: dict[str, list[tuple[str, str]]]):
    codes = sorted(names)
    pd.DataFrame({"code": codes, "name": [names[c] for c in codes], "left_after": [left.get(c, "") for c in codes],
                  "gaps": [";".join("~".join(x) for x in gaps.get(c, [])) for c in codes]}
                 ).to_csv(ledger / UNIVERSE_FILE, index=False)


def left_codes(eligible: set[str], old: dict[str, list[dict]], universe: dict[str, tuple[str, str]],
               last_done: str) -> tuple[dict[str, str], dict[str, str]]:
    """대상 목록에서 빠진 종목 → (빠지기 전 마지막 처리일, 이름). 전에 대상이었거나 장부에 거래가 있는 종목."""
    names = {r["code"]: r["name"] for rows in old.values() for r in rows}
    names.update({c: n for c, (n, _) in universe.items()})
    left = {c: (universe[c][1] if c in universe else "") or last_done for c in names if c not in eligible}
    return left, {c: names[c] for c in left}


# ---------- 계산에 반영 ----------
def out_spans(left: dict[str, str], gaps: dict[str, list[tuple[str, str]]]) -> dict[str, list[tuple[str, str]]]:
    """대상 목록에 없던 기간(양 끝 날짜는 포함하지 않음). 지금 빠져 있으면 끝이 없다."""
    out = {c: list(g) for c, g in gaps.items()}
    for c, day in left.items():
        out.setdefault(c, []).append((day, "9999-12-31"))
    return out


def block_new_signals(f: Features, spans: dict[str, list[tuple[str, str]]]):
    """목록에 없던 기간의 A 신호·C 셋업을 지운다. 지표·RS·게이트는 그대로 둔다."""
    for c, ranges in spans.items():
        if c in f.close.columns:
            for a, b in ranges:
                out = (f.close.index > a) & (f.close.index < b)
                f.first_a.loc[out, c] = False
                f.setup_c.loc[out, c] = False


def _last_traded_close(p: Panel, code: str, before: int) -> float | None:
    """before번째 거래일 전, 거래량이 있던 마지막 날의 종가."""
    j = p.codes.get_loc(code)
    c, v = p.close.values[:before, j], p.volume.values[:before, j]
    k = np.where((v > 0) & (c > 0))[0]
    return float(c[k[-1]]) if len(k) else None


def close_delisted(t: Trade, p: Panel, dates: list[str], known_until: str):
    """일봉이 끝난 상장폐지 종목의 열린 거래를 마지막 거래일 종가로 닫는다.

    청산일은 마지막 일봉 다음 거래일. 단, 보유로 이미 처리한 날(known_until까지)로 소급하지 않는다.
    """
    j = p.codes.get_loc(t.code)
    last_bar = int(np.where(~np.isnan(p.close.values[:, j]))[0][-1])
    if last_bar == len(dates) - 1:
        return                                       # 오늘도 일봉이 온다: 아직 거래되는 종목
    q = max(last_bar + 1, bisect_right(dates, known_until))
    if q >= len(dates):
        return
    t.status, t.exit_idx, t.exit_px, t.reason = "closed", q, _last_traded_close(p, t.code, q), "delist"


def _recorded(acc: str, r: dict, dates: list[str]) -> RecordedTrade:
    at = lambda d: min(bisect_left(dates, d), len(dates) - 1)
    i, px, half, closed = at(r["entry_date"]), float(r["entry_px"]), r["half"] == "True", r["status"] == "closed"
    return RecordedTrade(
        acc, r["code"], i, i, px, float("nan"), True, status=r["status"],
        exit_idx=at(r["exit_date"]) if closed else None, exit_px=float(r["exit_px"]) if closed else None,
        reason=r["reason"], half_idx=-1 if half else None, r1=K.TAKE_HALF if half else None,
        stop=px if half else px * (1 - K.STOP), last_idx=i,
        amount=float(r["amount"]), rec_ret=float(r["ret"]), rec_pnl=float(r["pnl"]) if closed else None)


def carry_over(acc: str, cands: list[Trade], old: list[dict], p: Panel, left: dict[str, str],
               delisted: set[str], spans: dict[str, list[tuple[str, str]]], last_done: str) -> list[Trade]:
    """후보 거래에 이전 장부를 반영한다: 빠진 종목의 새 진입 제거, 상장폐지 청산, 재계산할 수 없는 거래는 기록으로 대체."""
    dates = list(p.dates)
    col = {c: j for j, c in enumerate(p.codes)}
    row = {d: i for i, d in enumerate(dates)}
    close = p.close.values
    cands = [t for t in cands if not any(a < dates[t.entry_idx] < b for a, b in spans.get(t.code, []))]
    written = {(r["code"], r["entry_date"]): r for r in old}
    for t in cands:
        r = written.get((t.code, dates[t.entry_idx]))
        if r and r["reason"] == "delist" and r["exit_date"] in row:
            q = row[r["exit_date"]]                  # 이미 적은 폐지 청산은 그 종목이 다시 나타나도 그대로 둔다
            if t.status == "open" or t.exit_idx >= q:
                if t.half_idx is not None and t.half_idx >= q:
                    t.half_idx = t.r1 = None
                px, exact = float(r["exit_px"]), _last_traded_close(p, t.code, q)
                if exact is not None and abs(exact - px) < 0.006:      # 장부 값은 소수 둘째 자리까지만 있다
                    px = exact
                t.status, t.exit_idx, t.exit_px, t.reason = "closed", q, px, "delist"
        elif t.code in delisted and t.status == "open":
            known = left[t.code]
            if r and r["status"] == "open":          # 보유로 적은 마지막 날. 같은 날을 다시 돌리면 그날은 다시 쓴다
                known = max(known, last_done if last_done < dates[-1] else (dates[-2] if len(dates) > 1 else ""))
            close_delisted(t, p, dates, known)

    def has_bar(code: str, day: str) -> bool:
        return code in col and day in row and not np.isnan(close[row[day], col[code]])

    made = {(t.code, dates[t.entry_idx]) for t in cands}
    rec = []
    for r in old:
        if r["entry_date"] > dates[-1]:
            continue
        # 폐지 청산일에는 일봉이 없는 것이 정상이다
        need = [r["entry_date"]] + ([r["exit_date"]] if r["status"] == "closed" and r["reason"] != "delist"
                                    and r["exit_date"] <= dates[-1] else [])
        if not all(has_bar(r["code"], d) for d in need) or (
                r["code"] in left and (r["code"], r["entry_date"]) not in made):
            rec.append(_recorded(acc, r, dates))
    if rec:
        frozen = {(t.code, dates[t.entry_idx]) for t in rec}
        known = {(r["code"], r["entry_date"]) for r in old} - frozen
        broken = {t.code for t in rec}               # 일봉이 온전하지 않은 종목: 장부에 있던 거래만 다시 계산한다
        cands = [t for t in cands if t.code not in broken or (t.code, dates[t.entry_idx]) in known]
    return cands + rec


def nav_changes(ledger: Path, acc: str, rows: list[dict], dates: list[str], last_done: str) -> list[str]:
    """이미 적은 평가액과 다시 계산한 값이 다른 날(반올림 1원 차이는 뺀다)."""
    f = ledger / acc / "nav.csv"
    if not f.exists():
        return []
    old = pd.read_csv(f).set_index("date")["nav"].to_dict()
    new = {dates[r["idx"]]: r["nav"] for r in rows}
    return [d for d in sorted(old.keys() & new.keys())
            if _past(d, last_done, dates[-1]) and abs(round(new[d]) - old[d]) > 1]


def keep_past_nav(ledger: Path, acc: str, rows: list[dict], dates: list[str], last_done: str):
    """이미 적은 날의 평가액은 장부 값을 쓴다(일봉이 끊긴 종목은 과거 일별 가격을 모르고, 돌아와도 기록을 바꾸지 않는다)."""
    f = ledger / acc / "nav.csv"
    if not f.exists():
        return
    old = pd.read_csv(f).set_index("date").to_dict("index")
    for r in rows:
        d = dates[r["idx"]]
        if d in old and _past(d, last_done, dates[-1]):
            r.update(old[d])


# ---------- 이전 기록과 비교 ----------
def _past(day: str, last_done: str, as_of: str) -> bool:
    return day <= last_done and day < as_of


def compare_previous(old: list[dict], closed: list[dict], holdings: list[dict], last_done: str,
                     as_of: str) -> dict[str, list[tuple[str, str]]]:
    """이미 적은 거래가 달라졌는지 본다. 반환: lost_open·lost_closed(사라짐), changed(청산이 다름), added(과거 진입이 새로 생김)."""
    new = {(c["code"], c["entry_date"]): c for c in closed} | {(h["code"], h["entry_date"]): None for h in holdings}
    out = {"lost_open": [], "lost_closed": [], "changed": [], "added": []}
    seen = set()
    for r in old:
        key = (r["code"], r["entry_date"])
        seen.add(key)
        if r["entry_date"] > as_of:
            continue
        item, was_closed = (r["code"], r["name"]), r["status"] == "closed"
        if key not in new:
            out["lost_closed" if was_closed else "lost_open"].append(item)
            continue
        c = new[key]
        sig_old = (r["exit_date"], f"{float(r['ret']):.4f}") if was_closed and _past(r["exit_date"], last_done, as_of) else None
        # 장부의 ret은 소수 6자리다. 새 값도 같은 자리로 맞춘 뒤 비교해야 반올림 경계에서 헛경고가 없다
        sig_new = (c["exit_date"], f"{round(c['ret'], 6):.4f}") if c and _past(c["exit_date"], last_done, as_of) else None
        if sig_old != sig_new:
            out["changed"].append(item)
    for (code, entry), c in new.items():
        if (code, entry) not in seen and _past(entry, last_done, as_of):
            name = next(x["name"] for x in closed + holdings if x["code"] == code)
            out["added"].append((code, name))
    return out
