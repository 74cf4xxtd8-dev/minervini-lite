"""매일 장 마감 후 배치. 수집 → 지표·게이트 → A/C 후보 → 모의 계좌 재생 → 기록·현황 페이지·텔레그램.

모든 계산은 고정 시작일(DATA_START)부터 다시 한다. 따라서 실행이 빠지거나 두 번 돌아도 결과가 같다.

사용:
    python -m minervini.daily --ledger ledger --site site          # 평소
    python -m minervini.daily --force                              # 이미 처리한 날도 다시
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from minervini import alerts, collect, config as K, ftd, groups, records, report
from minervini.alerts import FINAL_BAR_TIME, KST, LAST_SCHEDULE
from minervini.indicators import Panel, compute
from minervini.portfolio import max_drawdown, nav_series, replay
from minervini.trades import arrays, c_orders, candidates_a, candidates_c
from minervini.universe import common_stocks

PAGE_URL = "https://74cf4xxtd8-dev.github.io/trend-following/"
FTD_START = "2011-12-01"          # FTD 상태는 긴 기간으로 계산(검증 기준과 같은 출발점)
MAX_LISTING_DROP = 0.02           # 대상 종목 수가 지난 처리일보다 이 비율 넘게 줄면 상장목록이 일부만 온 것으로 보고 멈춤
MIN_LISTING_DROP = 30             # 단, 이만큼은 줄어야 한다(종목이 적을 때 몇 개 차이로 멈추지 않게. 지금 2%는 약 51개)


def build_panel(long: pd.DataFrame) -> Panel:
    """긴 표 → 넓은 표. 종목 수가 너무 적은 날짜(휴장일 잡음)는 뺀다."""
    w = {k: long.pivot(index="date", columns="code", values=k).sort_index() for k in
         ["open", "high", "low", "close", "volume"]}
    cnt = w["close"].notna().sum(axis=1)
    keep = cnt >= 0.5 * cnt.max()
    w = {k: v.loc[keep].astype(float) for k, v in w.items()}
    return Panel(w["open"], w["high"], w["low"], w["close"], w["volume"])


def drop_unfinished_today(p: Panel, now: dt.datetime) -> Panel:
    """애프터마켓 마감 전에 수동 실행하면 오늘 막대가 미완성이므로 뺀다(20:05 KST 전)."""
    today = now.strftime("%Y-%m-%d")
    if p.dates[-1] == today and now.time() < FINAL_BAR_TIME:
        sl = slice(None, -1)
        return Panel(p.open.iloc[sl], p.high.iloc[sl], p.low.iloc[sl], p.close.iloc[sl], p.volume.iloc[sl])
    return p


def coverage(p: Panel) -> float:
    if len(p.dates) < 2:
        return 0.0
    a = p.close.iloc[-1].notna().sum()
    b = p.close.iloc[-2].notna().sum()
    return float(a / b) if b else 0.0


def _days_between(i: int, j: int) -> int:
    return j - i


def account_view(acc, res, nav_rows, p, f, names, dates, n, start_idx):
    close = f.close.values
    code_ix = {c: k for k, c in enumerate(p.codes)}
    holdings, closed = [], []
    for pos in res.positions:
        t = pos.trade
        name = names.get(t.code, t.code)
        if t.status == "closed":
            closed.append({"name": name, "code": t.code, "entry_date": dates[t.entry_idx], "exit_date": dates[t.exit_idx],
                           "ret": t.ret, "reason": t.reason, "pnl": pos.pnl, "exit_idx": t.exit_idx,
                           "entry_px": t.entry_px, "exit_px": t.exit_px, "amount": pos.amount, "half": t.half_idx is not None})
        elif isinstance(t, records.RecordedTrade):
            holdings.append({"name": name, "code": t.code, "entry_date": dates[t.entry_idx], "entry_px": t.entry_px,
                             "last_px": t.last_px, "mark": t.rec_ret, "half": t.half_idx is not None, "stop": t.stop,
                             "days": _days_between(t.entry_idx, n - 1), "amount": pos.amount, "stale": False})
        else:
            j = code_ix[t.code]
            col = close[: n, j]
            valid = np.where(~np.isnan(col))[0]
            li = int(valid[-1]) if len(valid) else t.entry_idx
            px = float(col[li])
            holdings.append({"name": name, "code": t.code, "entry_date": dates[t.entry_idx], "entry_px": t.entry_px,
                             "last_px": px, "mark": t.mark(px, n - 1), "half": t.half_idx is not None,
                             "stop": t.stop, "days": _days_between(t.entry_idx, n - 1), "amount": pos.amount,
                             "stale": li < n - 1 or not p.volume.values[n - 1, j] > 0})
    closed.sort(key=lambda x: x["exit_idx"], reverse=True)
    navs = [r["nav"] for r in nav_rows]
    last = nav_rows[-1] if nav_rows else {"nav": K.CAPITAL, "n_open": 0, "exposure": 0.0}
    rets = [c["ret"] for c in closed]
    last20 = sorted(closed, key=lambda x: x["exit_idx"])[-K.WIN_N:]
    wr = float(np.mean([c["ret"] > 0 for c in last20])) if len(last20) >= K.WIN_N else 0.0
    cushion = sum(c["pnl"] for c in last20) if last20 else 0.0
    return {
        "nav": last["nav"], "total_ret": last["nav"] / K.CAPITAL - 1, "mdd": max_drawdown(navs) if navs else 0.0,
        "n_open": len(holdings), "exposure": last.get("exposure", 0.0), "n_closed": len(closed),
        "win_rate": float(np.mean([r > 0 for r in rets])) if rets else None,
        "next_size": K.SIZE_BIG if (wr >= K.WIN_RATE and cushion > 0) else K.SIZE_SMALL,
        "holdings": sorted(holdings, key=lambda x: x["entry_date"]), "recent_closed": closed[:20],
        "all_closed": closed,
    }


def _name_list(items: list[tuple[str, str]], cap: int = 5) -> str:
    """[(코드, 이름)] → '이름(코드), …'. 길면 줄인다."""
    items = list(dict.fromkeys(items))
    more = f" 외 {len(items) - cap}개" if len(items) > cap else ""
    return ", ".join(f"{n}({c})" for c, n in items[:cap]) + more


def difference_warnings(acc: str, diff: dict, left: dict, n_missing: int) -> list[str]:
    """이전 장부와 달라진 거래 경고. 원인은 이번 실행에서 아는 사실로만 말한다."""
    out = []
    for kind, what in [("lost_open", "보유 거래가 장부에서 사라짐"), ("lost_closed", "과거 청산 거래가 장부에서 사라짐"),
                       ("changed", "과거 청산이 이전 기록과 다름"), ("added", "없던 과거 진입이 새로 생김")]:
        items = diff[kind]
        if not items:
            continue
        why = []
        if any(c in left for c, _ in items):
            why.append("상장목록에서 빠진 종목 있음, 그 종목의 일봉이 끊겼다 돌아왔을 수 있음")
        if n_missing:
            why.append(f"오늘 일봉을 못 받은 다른 종목 {n_missing}개 때문에 RS·게이트가 달라졌을 수 있음")
        why.append("가격 데이터 수정이나 규칙·대상 종목 변경 가능성")
        out.append(f"{acc} 계좌: {what} {len(items)}건 {_name_list(items)}({', '.join(why)})")
    return out


def left_warnings(acc: str, res, p: Panel, dates: list, names: dict, left: dict, last_done: str) -> list[str]:
    """목록에서 빠졌거나 일봉이 끊긴 종목의 거래를 어떻게 처리했는지 알린다."""
    out, kept_open, kept_closed, held = [], [], [], []
    for pos in res.positions:
        t = pos.trade
        item = (t.code, names.get(t.code, t.code))
        if isinstance(t, records.RecordedTrade):
            (kept_open if t.status == "open" else kept_closed).append(item)
        elif t.status == "open" and t.code in left:
            held.append(item)
        elif t.reason == "delist" and (dates[t.exit_idx] > last_done or t.exit_idx == len(dates) - 1):
            c, v = p.close[t.code].values, p.volume[t.code].values
            halted = not v[np.where(~np.isnan(c))[0][-1]] > 0
            out.append(f"{acc} 보유 종목 상장폐지: {_name_list([item])} 마지막 거래일 종가 {t.exit_px:,.0f}원에 닫은 것으로 기록"
                       + ("(거래정지 상태로 폐지, 실제 회수액과 다를 수 있음)" if halted else ""))
    if held:
        out.append(f"{acc} 보유 종목이 대상 목록에서 빠짐: {_name_list(held)}(새로 사지 않고 기존 거래만 계산)")
    if kept_open:
        out.append(f"{acc} 보유 종목의 일봉이 끊김: {_name_list(kept_open)}(마지막 기록으로 유지, 확인 필요)")
    if kept_closed:
        out.append(f"{acc} 청산 종목의 일봉이 끊김: {_name_list(kept_closed)}(이전 기록 유지)")
    return out


def write_ledger(ledger: Path, acc: str, view: dict, nav_rows: list, dates):
    d = ledger / acc
    d.mkdir(parents=True, exist_ok=True)
    rows = []
    for c in sorted(view["all_closed"], key=lambda x: (x["entry_date"], x["code"])):
        rows.append({"status": "closed", "code": c["code"], "name": c["name"], "entry_date": c["entry_date"],
                     "entry_px": round(c["entry_px"], 2), "amount": round(c["amount"]), "half": c["half"],
                     "exit_date": c["exit_date"], "exit_px": round(c["exit_px"], 2), "ret": round(c["ret"], 6),
                     "pnl": round(c["pnl"]), "reason": c["reason"]})
    for h in view["holdings"]:
        rows.append({"status": "open", "code": h["code"], "name": h["name"], "entry_date": h["entry_date"],
                     "entry_px": round(h["entry_px"], 2), "amount": round(h["amount"]), "half": h["half"],
                     "exit_date": "", "exit_px": "", "ret": round(h["mark"], 6), "pnl": "", "reason": ""})
    cols = ["status", "code", "name", "entry_date", "entry_px", "amount", "half", "exit_date", "exit_px", "ret", "pnl", "reason"]
    pd.DataFrame(rows, columns=cols).to_csv(d / "trades.csv", index=False)
    pd.DataFrame([{"date": dates[r["idx"]], "nav": round(r["nav"]), "realized": round(r["realized"]),
                   "unrealized": round(r["unrealized"]), "n_open": r["n_open"], "exposure": round(r["exposure"], 4)}
                  for r in nav_rows], columns=["date", "nav", "realized", "unrealized", "n_open", "exposure"]
                 ).to_csv(d / "nav.csv", index=False)


BOARD_COLS = ["sector", "members", "nh10", "frac", "setups", "rel20", "rank", "order"]
TAG_COLS = ["sector", "sector_rank", "sector_order", "sector_frac", "peer_nh10", "crowded"]


def group_status(p, f, fetch_sectors, a_signals, orders, views) -> dict:
    """그룹 현황(기록용). 실패해도 배치는 계속한다."""
    try:
        try:
            sec, src_err = fetch_sectors(), None
        except Exception as e:
            sec, src_err = None, f"업종 목록 실패({type(e).__name__})"
        board = groups.sector_board(p, f, sec)
        codes = {s["code"] for s in a_signals} | {o["code"] for o in orders}
        for v in views.values():
            codes |= {h["code"] for h in v["holdings"]}
        codes &= set(p.codes)      # 일봉이 없어 장부 기록으로만 이어 가는 종목은 뺀다
        tags = groups.tag_codes(p, f, sec, board, sorted(codes))
        s = groups.gate_cycle_start(f.gate_open)
        ranked = board[board["rank"].notna() | board["order"].notna()]
        rows = [{k: (None if pd.isna(r[k]) else (round(float(r[k]), 4) if k in ("frac", "rel20") else
                     (r[k] if k == "sector" else int(r[k])))) for k in BOARD_COLS} for _, r in ranked.iterrows()]
        sample = {c: sec.get(c) for c in ("005930", "000660", "035420", "263750")} if sec is not None else {}
        return {"board": rows, "tags": tags, "cycle_start": None if s is None else str(p.dates[s]),
                "error": src_err, "n_sectors": int(board["sector"].nunique()),
                "source": getattr(sec, "name", None), "sample": sample}
    except Exception as e:  # 기록용 기능이 배치를 멈추지 않게
        return {"board": [], "tags": {}, "cycle_start": None, "error": f"그룹 계산 실패({type(e).__name__}: {e})"}


def write_groups(ledger: Path, as_of: str, g: dict, a_signals, orders):
    """ledger/groups/: 날짜별 업종 순위와, 그날 A 신호·C 주문 종목의 그룹 표시를 누적한다."""
    d = ledger / "groups"
    board = [{"date": as_of, **r} for r in g.get("board", [])[:15]]
    groups.append_csv(d / "sectors.csv", board, ["date"] + BOARD_COLS, as_of)
    rows = []
    for kind, items in (("A_signal", a_signals), ("C_order", orders)):
        for s in items:
            t = g.get("tags", {}).get(s["code"])
            if t:
                rows.append({"date": as_of, "kind": kind, "code": s["code"], "name": s["name"], **t})
    groups.append_csv(d / "tags.csv", rows, ["date", "kind", "code", "name"] + TAG_COLS, as_of)


def send_telegram(text: str) -> str:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat:
        return "skipped(no secrets)"
    import requests
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          data={"chat_id": chat, "text": text, "disable_web_page_preview": "true"}, timeout=20)
        return f"sent({r.status_code})"
    except Exception as e:  # 알림 실패가 배치를 멈추지 않게
        return f"failed({type(e).__name__})"


def set_output(key: str, val: str):
    f = os.environ.get("GITHUB_OUTPUT")
    if f:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(f"{key}={val}\n")


def previous_universe(ledger: Path) -> tuple[int | None, str]:
    """지난 처리일의 대상 종목 수(summary.json)와 경고. 기록이 없으면 None.

    파일이 깨져 있으면 배치를 멈추지 않고 universe.csv에서 센다. summary.json은 처리가 끝나면 새로 쓰인다.
    """
    f = ledger / "summary.json"
    if not f.exists():
        return None, ""
    try:
        n = json.loads(f.read_text(encoding="utf-8"))["universe"]
        if type(n) is int and n > 0:
            return n, ""
    except (ValueError, KeyError, TypeError):      # 깨진 JSON·글자, 항목 없음, 객체가 아님
        pass
    n = sum(not left for _, left in records.read_universe(ledger).values())
    return n or None, "지난 summary.json을 읽지 못함(" + ("대상 종목 수는 universe.csv로 비교함)" if n else "대상 종목 수가 줄었는지 확인 못 함)")


def run(ledger: Path, site: Path, force: bool, now: dt.datetime, schedule: str | None,
        fetch_listing=collect.listing, fetch_index=collect.index_daily, fetch_many=collect.fetch_many,
        fetch_sectors=collect.sectors, event: str | None = None) -> dict:
    lst = fetch_listing()
    cs = common_stocks(lst)
    names = dict(zip(cs["Code"], cs["Name"]))
    codes = cs["Code"].tolist()

    last_file = ledger / "last_date.txt"
    last_done = last_file.read_text().strip() if last_file.exists() else ""
    days = []                          # 확인한 완성된 거래일(멈춤 메시지용)

    def stop(why: str) -> dict:
        day, final = alerts.batch_day(now), schedule == LAST_SCHEDULE
        return {"status": "data_incomplete", "message": alerts.stop_message(why, last_done, days, day, final),
                "notify": alerts.should_notify(schedule, LAST_SCHEDULE, event), "batch_day": day}

    if last_done and not force:
        # 대표 종목 하나로 새 거래일이 있는지 먼저 본다(없으면 전 종목 수집을 건너뜀)
        pc = "005930" if "005930" in codes or not codes else codes[0]
        probe = fetch_many([pc], (now - dt.timedelta(days=14)).strftime("%Y-%m-%d"))
        if pc in probe.frames and len(probe.frames[pc]):
            pd_ = [str(x)[:10] for x in probe.frames[pc].index]
            latest = pd_[-1]
            if latest == now.strftime("%Y-%m-%d") and now.time() < FINAL_BAR_TIME:
                latest = pd_[-2] if len(pd_) > 1 else latest
            days = [d for d in pd_ if d <= latest]
            if latest <= last_done:
                return {"status": "already_done", "as_of": latest}

    # 상장목록이 일부만 온 날 처리하면 빠진 종목의 그날 진입이 영영 사라진다(목록에서 빠진 것으로 기록되므로)
    before, summary_warning = previous_universe(ledger)
    drop = before - len(codes) if before else 0
    shrunk = drop >= MIN_LISTING_DROP and drop > MAX_LISTING_DROP * before
    if shrunk and (not force or not codes):
        return stop(f"대상 종목 수가 {before:,}개에서 {len(codes):,}개로 줄어듦(상장목록이 일부만 온 것으로 보임. "
                    "목록이 맞으면 daily를 force로 실행)")

    # 장부에 거래가 있거나 전에 대상이던 종목은 목록에서 빠져도 계속 받는다(거래·RS·게이트의 과거가 바뀌지 않게)
    old = records.read_trades(ledger)
    known = records.read_universe(ledger)
    left, left_names = records.left_codes(set(codes), old, known, last_done)
    names.update(left_names)
    listed = set(lst["Code"].astype(str).str.zfill(6))     # 이름·시장 거름 전. 여기에도 없으면 상장폐지로 본다
    r = fetch_many(sorted({*codes, *left}), K.DATA_START)
    no_bars = {c for c in {*codes, *left} if c not in r.frames or len(r.frames[c]) == 0}
    in_ledger = {}
    for t in (t for rows in old.values() for t in rows):
        in_ledger.setdefault(t["code"], []).append(t)
    lost = sorted(c for c in in_ledger if c in listed and (c in no_bars or records.truncated(r.frames[c], in_ledger[c])))
    if lost:
        return stop(f"장부에 있는 종목의 일봉을 받지 못함(실패·빈 표·일부만 옴): {_name_list([(c, names[c]) for c in lost])}")
    n_missing = len(no_bars & set(codes))
    if n_missing / max(1, len(codes)) > 0.02:
        return stop(f"일봉 수집 실패 {n_missing}/{len(codes)}종목")
    p = build_panel(collect.to_long(r.frames))
    p = drop_unfinished_today(p, now)
    as_of = p.dates[-1]
    cov = coverage(p)
    if cov < K.MIN_COVERAGE:
        return stop(f"{as_of} 데이터가 {cov * 100:.0f}%만 들어옴")

    if as_of <= last_done and not force:
        return {"status": "already_done", "as_of": as_of}

    f = compute(p)
    gaps = records.read_gaps(ledger)
    for c in codes:                    # 오늘 목록에 돌아온 종목: 빠져 있던 기간을 기억한다
        if c in known and known[c][1] and known[c][1] < as_of:
            gaps.setdefault(c, []).append((known[c][1], as_of))
    spans = records.out_spans(left, gaps)
    records.block_new_signals(f, spans)
    a = arrays(p, f)
    dates = list(p.dates)
    n = len(dates)
    start_idx = next((i for i, d in enumerate(dates) if d >= K.PAPER_START), n)

    cands = {"A": candidates_a(p, f, a, start_idx), "C": candidates_c(p, f, a)}
    code_ix = {c: k for k, c in enumerate(p.codes)}
    views, nav_rows_all, results, diffs, nav_diffs = {}, {}, {}, {}, {}
    for acc, cl in cands.items():
        cands[acc] = cl = records.carry_over(acc, cl, old[acc], p, left, set(left) - listed, spans, last_done)
        res = replay(cl, start_idx)
        rows = nav_series(res, f.close.values, code_ix, start_idx, n)
        view = account_view(acc, res, rows, p, f, names, dates, n, start_idx)
        diffs[acc] = records.compare_previous(old[acc], view["all_closed"], view["holdings"], last_done, as_of)
        # 이미 적은 평가액 유지: 일봉이 끊긴 거래가 있거나, 목록 밖 종목의 거래가 있고 거래 기록이 그대로일 때.
        # 거래가 달라졌으면(규칙 변경·가격 수정) 평가액도 다시 계산한 값을 쓴다
        if any(isinstance(x.trade, records.RecordedTrade) for x in res.positions) or (
                any(x.trade.code in left for x in res.positions) and not any(diffs[acc].values())):
            records.keep_past_nav(ledger, acc, rows, dates, last_done)
            view = account_view(acc, res, rows, p, f, names, dates, n, start_idx)
        nav_diffs[acc] = records.nav_changes(ledger, acc, rows, dates, last_done)
        results[acc], nav_rows_all[acc], views[acc] = res, rows, view

    warnings = []
    if lst.attrs.get("fallback"):
        warnings.append("종목 목록: " + lst.attrs["fallback"])
    if summary_warning:
        warnings.append(summary_warning)
    if shrunk:
        warnings.append(f"대상 종목 수가 {before:,}개에서 {len(codes):,}개로 줄었지만 force 실행이라 처리함(빠진 종목은 새로 사지 않음)")
    for acc in views:
        warnings += difference_warnings(acc, diffs[acc], left, len(no_bars))
        if nav_diffs[acc] and not any(diffs[acc].values()):      # 거래가 달라졌으면 위 경고로 충분하다
            warnings.append(f"{acc} 계좌: 과거 평가액 {len(nav_diffs[acc])}일이 이전 기록과 다름({nav_diffs[acc][0]}부터, "
                            "늦게 온 일봉이나 가격 데이터 수정 가능성)")
        warnings += left_warnings(acc, results[acc], p, dates, names, left, last_done)
        stale = [h["name"] for h in views[acc]["holdings"] if h["stale"]]
        if stale:
            warnings.append(f"{acc} 보유 중 오늘 거래 없는 종목: {', '.join(stale[:5])}(거래정지 가능성)")

    # 오늘 일어난 일
    events = []
    taken_ids = {acc: {id(pos.trade) for pos in results[acc].positions} for acc in results}
    for acc in results:
        for pos in results[acc].positions:
            t = pos.trade
            nm = names.get(t.code, t.code)
            if t.entry_idx == n - 1:
                events.append({"account": acc, "kind": "entry", "name": nm, "code": t.code, "what": "신규 진입",
                               "price": t.entry_px, "ret": None})
            if t.half_idx == n - 1:
                events.append({"account": acc, "kind": "half", "name": nm, "code": t.code, "what": "+12% 절반 익절",
                               "price": t.entry_px * (1 + t.r1), "ret": t.r1})
            if t.status == "closed" and t.exit_idx == n - 1:
                events.append({"account": acc, "kind": "exit", "name": nm, "code": t.code,
                               "what": "청산(" + report.REASON.get(t.reason, t.reason) + ")",
                               "price": t.exit_px, "ret": t.ret})

    # A 오늘 신호와 처리 결과
    a_signals = []
    for t in cands["A"]:
        if t.entry_idx != n - 1 or isinstance(t, records.RecordedTrade):
            continue
        if id(t) in taken_ids["A"]:
            skip = ""
        elif n - 1 < start_idx:
            skip = "모의 시작 전"
        elif not t.gate:
            skip = "게이트 닫힘"
        else:
            skip = "자리 없음·보유 중"
        a_signals.append({"name": names.get(t.code, t.code), "code": t.code, "close": t.entry_px, "rs": t.rs,
                          "taken": id(t) in taken_ids["A"], "skip": skip})
    a_signals.sort(key=lambda s: -s["rs"])

    orders = []
    closes = f.close.values[n - 1]
    for j, piv, rs in c_orders(f, n - 1):
        code = p.codes[j]
        orders.append({"name": names.get(code, code), "code": code, "close": float(closes[j]), "pivot": piv,
                       "limit": piv * (1 + K.GAP_LIMIT), "gap_to_pivot": piv / closes[j] - 1, "rs": rs})

    gate_today = {"open": bool(f.gate_open.iloc[-1]), "nh_pct": float(f.nh_pct.iloc[-1]),
                  "breadth": float(f.breadth.iloc[-1])}
    gate_hist = [{"date": d, "nh_pct": float(f.nh_pct.loc[d]), "breadth": float(f.breadth.loc[d]),
                  "open": bool(f.gate_open.loc[d])} for d in dates[-20:]][::-1]

    ftd_states = {}
    for syms, name in [(("^KS11", "KS11"), "코스피"), (("^KQ11", "KQ11"), "코스닥")]:
        err = None
        for sym in syms:   # Yahoo 지수(검증한 기준) → 안 되면 KRX 캐시
            try:
                idx = fetch_index(sym, FTD_START)
                idx = idx[[str(x)[:10] <= as_of for x in idx.index]]
                ftd_states[name] = {**ftd.state(idx), "source": sym}
                break
            except Exception as e:
                err = type(e).__name__
        else:
            ftd_states[name] = {"in_correction": False, "last_ftd": None, "error": err}

    group_ctx = group_status(p, f, fetch_sectors, a_signals, orders, views)

    ctx = {
        "as_of": as_of, "generated": now.strftime("%Y-%m-%d %H:%M KST"), "gate": gate_today,
        "ftd": ftd_states, "warnings": warnings, "events": events, "a_signals": a_signals, "c_orders": orders,
        "gate_history": gate_hist, "groups": group_ctx,
        "accounts": {acc: {k: v for k, v in views[acc].items() if k != "all_closed"} for acc in views},
        "nav_series": {acc: [(dates[r["idx"]], r["nav"]) for r in nav_rows_all[acc]] for acc in nav_rows_all},
        "universe": len(codes), "coverage": cov,
    }

    # 기록
    ledger.mkdir(parents=True, exist_ok=True)
    for acc in views:
        write_ledger(ledger, acc, views[acc], nav_rows_all[acc], dates)
    pd.DataFrame(orders, columns=["name", "code", "close", "pivot", "limit", "gap_to_pivot", "rs"]).round(4).to_csv(
        ledger / "c_orders_next.csv", index=False)
    write_groups(ledger, as_of, group_ctx, a_signals, orders)
    records.write_universe(ledger, names, left, gaps)
    summary = {k: ctx[k] for k in ["as_of", "generated", "gate", "ftd", "warnings", "universe", "coverage"]}
    summary["groups_top"] = [r["sector"] for r in group_ctx.get("board", [])[:groups.TOP]]
    summary["accounts"] = {acc: {k: views[acc][k] for k in ["nav", "total_ret", "mdd", "n_open", "n_closed",
                                                             "win_rate", "next_size"]} for acc in views}
    (ledger / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    last_file.write_text(as_of + "\n")

    site.mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text(report.build_html(ctx), encoding="utf-8")
    (site / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, default=str), encoding="utf-8")
    return {"status": "processed", "as_of": as_of, "ctx": ctx, "telegram": report.telegram_text(ctx, PAGE_URL)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", default="ledger")
    ap.add_argument("--site", default="site")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-telegram", action="store_true")
    args = ap.parse_args(argv)
    now = dt.datetime.now(KST)
    out = run(Path(args.ledger), Path(args.site), args.force, now, os.environ.get("SCHEDULE"),
              event=os.environ.get("GITHUB_EVENT_NAME"))
    status = out["status"]
    print(f"status={status} as_of={out.get('as_of', '-')}")
    set_output("status", status)
    if status == "processed":
        print(out["telegram"])
        for name, st in out["ctx"]["ftd"].items():
            print(f"FTD {name}: {json.dumps(st, ensure_ascii=False)}")
        g = out["ctx"]["groups"]
        print("GROUPS:", json.dumps({"error": g.get("error"), "n_sectors": g.get("n_sectors"),
                                     "source": g.get("source"), "sample": g.get("sample"),
                                     "cycle_start": g.get("cycle_start"), "top": g.get("board", [])[:6]},
                                    ensure_ascii=False, default=str))
        if not args.no_telegram:
            print("telegram:", send_telegram(out["telegram"]))
        s = os.environ.get("GITHUB_STEP_SUMMARY")
        if s:
            with open(s, "a", encoding="utf-8") as fh:
                fh.write("```\n" + out["telegram"] + "\n```\n")
    elif status == "data_incomplete":
        print(out["message"])
        if out.get("notify") and not args.no_telegram:
            if alerts.already_sent(out["batch_day"]):
                print("telegram: skipped(오늘 이미 멈춤 알림을 보냄)")
            else:
                sent = send_telegram(f"[trend-following] ⚠ {out['message']}")
                print("telegram:", sent)
                if sent == "sent(200)":
                    print(alerts.mark_line(out["batch_day"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
