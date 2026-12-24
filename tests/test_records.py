"""장부 이어 붙이기(minervini/records.py) 시험. 합성 시세와 배치 실행 도우미는 재현 시험과 같은 것을 쓴다."""
import shutil

import numpy as np
import pandas as pd
import pytest

from minervini import config as K, daily, records
from test_ledger_missing import DATES, DAY0, DAY1, FRAMES, run_day, trades

DAYS = [str(d.date()) for d in DATES[-7:]]          # DAY0 다음 거래일부터 끝까지
ALL = set(FRAMES)


def nav(ledger, acc):
    return pd.read_csv(ledger / acc / "nav.csv")


def warns(out, *words):
    return [w for w in out["ctx"]["warnings"] if all(x in w for x in words)]


@pytest.fixture(scope="module")
def full(tmp_path_factory):
    """아무 문제 없이 하루씩 끝까지 돌린 장부들. {날짜: 폴더}."""
    root = tmp_path_factory.mktemp("full")
    led, out = root / "work", {}
    for day in [DAY0] + DAYS:
        assert run_day(led, day)["status"] == "processed"
        shutil.copytree(led, root / day)
        out[day] = root / day
    return out


@pytest.fixture
def ledger(full, tmp_path):
    shutil.copytree(full[DAY0], tmp_path / "ledger")
    return tmp_path / "ledger"


def held_code(full, acc):
    """DAY0에 보유 중이고 마지막 날까지 계속 보유하는 종목(그래야 처리 차이만 남는다)."""
    a, b = trades(full[DAY0], acc), trades(full[DAYS[-1]], acc)
    both = set(a[a.status == "open"].code) & set(b[b.status == "open"].code)
    one = [c for c in sorted(both) if (a.code == c).sum() == 1 and (b.code == c).sum() == 1]
    assert one
    return one[0]


def check_past_kept(before, after, acc, day):
    """day까지 적은 평가액과 청산이 그대로인지."""
    o, n = nav(before, acc), nav(after, acc)
    pd.testing.assert_frame_equal(n[n.date <= day].reset_index(drop=True), o)
    a, b = trades(before, acc), trades(after, acc)
    pd.testing.assert_frame_equal(b[(b.status == "closed") & (b.exit_date <= day)].reset_index(drop=True),
                                  a[a.status == "closed"].reset_index(drop=True))
    assert set(zip(a.code, a.entry_date)) <= set(zip(b.code, b.entry_date))
    assert n["n_open"].iloc[-1] == (b.status == "open").sum()


# ---------- 상장폐지 ----------
@pytest.mark.parametrize("acc", ["A", "C"])
def test_delisted_holding_is_closed_once_at_last_traded_close(full, ledger, tmp_path, acc):
    code = held_code(full, acc)
    for k, day in enumerate(DAYS):
        prev = tmp_path / f"prev{k}"
        shutil.copytree(ledger, prev)
        out = run_day(ledger, day, listed=ALL - {code}, ends={code: DAY0})
        assert out["status"] == "processed"
        check_past_kept(prev, ledger, acc, DAY0 if k == 0 else DAYS[k - 1])
        r = trades(ledger, acc).query("code == @code").iloc[0]
        assert (r.status, r.reason, r.exit_date) == ("closed", "delist", DAY1)
        assert r.exit_px == pytest.approx(FRAMES[code].loc[DAY0, "Close"], abs=0.01)
        assert not warns(out, "이전 기록과 다름") and not warns(out, "사라짐")
        assert bool(warns(out, acc, "상장폐지", code)) == (k == 0)      # 닫은 날 한 번만 알린다
    # 폐지일의 평가 수익률은 전날 평가와 같다(비용을 두 번 떼지 않는다)
    old = trades(full[DAY0], acc).query("code == @code").iloc[0]
    assert r.ret == pytest.approx(old.ret, abs=1e-6)


def test_delisting_after_halt_uses_last_traded_close_and_says_so(full, ledger, monkeypatch):
    code = held_code(full, "A")
    f = FRAMES[code].copy()
    last = f.loc[DAY1, "Close"]
    f.loc[DAYS[1]:, ["Open", "High", "Low", "Volume"]] = 0
    f.loc[DAYS[1]:, "Close"] = last
    monkeypatch.setitem(FRAMES, code, f)
    for day in DAYS[:3]:
        run_day(ledger, day)
    assert trades(ledger).query("code == @code").status.tolist() == ["open"]
    before = nav(ledger, "A")
    out = run_day(ledger, DAYS[3], listed=ALL - {code}, ends={code: DAYS[2]})
    r = trades(ledger).query("code == @code").iloc[0]
    assert (r.reason, r.exit_date) == ("delist", DAYS[3])              # 정지 첫날로 소급하지 않는다
    assert r.exit_px == pytest.approx(last, abs=0.01)
    assert warns(out, code, "거래정지 상태로 폐지")
    pd.testing.assert_frame_equal(nav(ledger, "A").iloc[:len(before)], before)


def test_late_listing_update_does_not_backdate_the_exit(full, ledger):
    """일봉은 DAY0에 끝났는데 목록에는 하루 더 남아 있던 경우: 이미 적은 날로 소급해 닫지 않는다."""
    code = held_code(full, "A")
    run_day(ledger, DAYS[0], ends={code: DAY0})
    before = nav(ledger, "A")
    run_day(ledger, DAYS[1], listed=ALL - {code}, ends={code: DAY0})
    r = trades(ledger).query("code == @code").iloc[0]
    assert (r.reason, r.exit_date) == ("delist", DAYS[1])
    pd.testing.assert_frame_equal(nav(ledger, "A").iloc[:len(before)], before)


# ---------- 목록에서 빠졌지만 일봉은 계속 오는 종목 ----------
@pytest.mark.parametrize("acc", ["A", "C"])
def test_no_new_entry_after_leaving_the_list(full, ledger, acc):
    end = trades(full[DAYS[-1]], acc)
    new = sorted(set(end[end.entry_date > DAY0].code))
    assert new                                                         # 목록에 있었다면 새로 샀을 종목
    for day in DAYS:
        out = run_day(ledger, day, listed=ALL - set(new))
        assert out["status"] == "processed"
        assert not {o["code"] for o in out["ctx"]["c_orders"]} & set(new)
        assert not {s["code"] for s in out["ctx"]["a_signals"]} & set(new)
    t = trades(ledger, acc)
    assert not len(t[t.code.isin(new) & (t.entry_date > DAY0)])
    # 그 종목의 이전 거래는 그대로 이어진다
    old = trades(full[DAY0], acc)
    assert set(zip(*old[old.code.isin(new)][["code", "entry_date"]].values.T)) <= set(zip(t.code, t.entry_date))


@pytest.mark.parametrize("acc", ["A", "C"])
def test_held_stock_that_left_the_list_is_still_calculated(full, ledger, acc):
    code = held_code(full, acc)
    for day in DAYS:
        out = run_day(ledger, day, listed=ALL - {code})
        assert warns(out, acc, "대상 목록에서 빠짐", code)
    a, b = trades(full[DAYS[-1]], acc), trades(ledger, acc)
    assert a[a.code == code].to_csv(index=False) == b[b.code == code].to_csv(index=False)


def test_leaving_stocks_do_not_change_past_rs_and_gate(full, ledger, tmp_path):
    """장부와 상관없는 종목이 한꺼번에 빠져도 RS·게이트의 과거가 같아 이전 거래가 바뀌지 않는다."""
    used = {c for acc in "AC" for c in trades(full[DAYS[0]], acc).code}
    weak = sorted(ALL - used, key=lambda c: FRAMES[c].Close.iloc[-1] / FRAMES[c].Close.iloc[-126])
    gone = set(weak[:20])                                              # RS 하위 종목이 빠지면 나머지의 순위가 크게 밀린다
    assert len(gone) == 20
    forgot = tmp_path / "forgot"                                       # 대조: 빠진 종목을 잊으면 과거가 실제로 바뀐다
    shutil.copytree(ledger, forgot)
    (forgot / records.UNIVERSE_FILE).unlink()
    assert warns(run_day(forgot, DAY1, listed=ALL - gone), "계좌")
    out = run_day(ledger, DAY1, listed=ALL - gone)
    assert out["status"] == "processed" and not out["ctx"]["warnings"]
    for acc in "AC":
        for f in ("trades.csv", "nav.csv"):
            assert (ledger / acc / f).read_text(encoding="utf-8") == (full[DAY1] / acc / f).read_text(encoding="utf-8")


def test_ledger_written_before_this_change_has_no_universe_file(full, ledger):
    code = held_code(full, "A")
    (ledger / records.UNIVERSE_FILE).unlink()
    out = run_day(ledger, DAY1, listed=ALL - {code}, ends={code: DAY0})
    assert out["status"] == "processed"
    check_past_kept(full[DAY0], ledger, "A", DAY0)
    u = records.read_universe(ledger)
    assert u[code] == ("종목" + code, DAY0) and len(u) == len(ALL)


# ---------- 일봉이 끊긴 종목 ----------
@pytest.mark.parametrize("acc", ["A", "C"])
@pytest.mark.parametrize("how", ["fail", "empty"])
def test_unlisted_holding_without_bars_keeps_record_and_value(full, ledger, acc, how):
    code = held_code(full, acc)
    old = trades(full[DAY0], acc).query("code == @code")
    for k, day in enumerate(DAYS):
        out = run_day(ledger, day, listed=ALL - {code}, **{how: (code,)})
        assert out["status"] == "processed"                            # 영원히 멈추지 않는다
        assert (ledger / "last_date.txt").read_text().strip() == day
        assert warns(out, acc, "일봉이 끊김", code)
        now = trades(ledger, acc).query("code == @code")
        assert now.to_csv(index=False) == old.to_csv(index=False)      # 기록 그대로
        n0, n1 = nav(full[DAY0], acc), nav(ledger, acc)
        pd.testing.assert_frame_equal(n1.iloc[:len(n0)], n0)
        assert len(n1) == len(n0) + k + 1
        t = trades(ledger, acc)
        last = n1.iloc[-1]
        op = t[t.status == "open"]
        assert last.n_open == len(op)                                  # 자리와 노출에 계속 들어간다
        assert last.nav == pytest.approx(K.CAPITAL + t.pnl.sum() + (op.amount * op.ret).sum(), abs=30)
        h = next(h for h in out["ctx"]["accounts"][acc]["holdings"] if h["code"] == code)
        assert h["last_px"] == pytest.approx(FRAMES[code].loc[DAY0, "Close"], rel=1e-3) or h["half"]


@pytest.mark.parametrize("acc", ["A", "C"])
def test_unlisted_closed_trade_without_bars_is_unchanged(full, ledger, acc):
    t = trades(full[DAY0], acc)
    done = sorted(set(t[t.status == "closed"].code) - set(t[t.status == "open"].code))[0]
    out = run_day(ledger, DAY1, listed=ALL - {done}, empty=(done,))
    assert out["status"] == "processed" and warns(out, acc, "일봉이 끊김", done)
    check_past_kept(full[DAY0], ledger, acc, DAY0)


@pytest.mark.parametrize("bars", [5, 120])
def test_truncated_bars_are_treated_as_missing(full, ledger, monkeypatch, bars):
    """앞부분이 잘린 일봉: 상장 중이면 그날을 멈추고, 목록 밖이면 기록을 유지한다."""
    code = held_code(full, "A")
    monkeypatch.setitem(FRAMES, code, FRAMES[code].iloc[-bars:])
    out = run_day(ledger, DAY1)
    assert out["status"] == "data_incomplete" and code in out["message"]
    out = run_day(ledger, DAY1, listed=ALL - {code})
    assert out["status"] == "processed" and warns(out, "A", "일봉이 끊김", code)
    check_past_kept(full[DAY0], ledger, "A", DAY0)


@pytest.mark.parametrize("acc", ["A", "C"])
def test_bars_coming_back_off_list_do_not_rewrite_past_value(full, ledger, tmp_path, acc):
    """목록 밖 보유 종목의 일봉이 이틀 끊겼다 돌아와도 이미 적은 평가액은 그대로다."""
    code = held_code(full, acc)
    for k, day in enumerate(DAYS[:5]):
        prev = tmp_path / f"p{k}"
        shutil.copytree(ledger, prev)
        out = run_day(ledger, day, listed=ALL - {code}, fail=(code,) if k < 2 else ())
        check_past_kept(prev, ledger, acc, ([DAY0] + DAYS)[k])
        assert not warns(out, "이전 기록과 다름")


def test_bars_coming_back_with_listing_restore_normal_calculation(full, ledger):
    """목록에도 돌아오면 정상 계산으로 돌아가고, 과거 평가액이 달라졌다고 알린다."""
    code = held_code(full, "A")
    run_day(ledger, DAYS[0], listed=ALL - {code}, fail=(code,))
    assert warns(run_day(ledger, DAYS[1]), "A 계좌", "과거 평가액 1일", DAYS[0])
    for f in ("trades.csv", "nav.csv"):
        assert (ledger / "A" / f).read_text(encoding="utf-8") == (full[DAYS[1]] / "A" / f).read_text(encoding="utf-8")


@pytest.mark.parametrize("acc", ["A", "C"])
def test_listed_ledger_stock_without_bars_stops_the_day_then_recovers(full, ledger, acc):
    code = held_code(full, acc)
    out = run_day(ledger, DAY1, empty=(code,))
    assert out["status"] == "data_incomplete" and code in out["message"] and "종목" + code in out["message"]
    assert run_day(ledger, DAY1)["status"] == "processed"              # 다음 회차에 받아지면 그대로 처리
    assert (ledger / acc / "trades.csv").read_text(encoding="utf-8") == (full[DAY1] / acc / "trades.csv").read_text(encoding="utf-8")


def test_empty_tables_count_toward_the_two_percent_limit(full, ledger):
    used = {c for acc in "AC" for c in trades(ledger, acc).code}
    other = sorted(ALL - used)
    assert run_day(ledger, DAY1, empty=other[:1], fail=other[1:2])["status"] == "data_incomplete"      # 2/80 = 2.5%
    assert run_day(ledger, DAY1, empty=other[:1])["status"] == "processed"


def test_stop_message_is_sent_only_at_the_last_schedule(full, ledger, monkeypatch):
    code = held_code(full, "A")
    assert run_day(ledger, DAY1, fail=(code,))["notify"] is False
    monkeypatch.setattr(daily, "LAST_SCHEDULE", None)                  # run_day는 schedule=None으로 돈다
    assert run_day(ledger, DAY1, fail=(code,))["notify"] is True


# ---------- 일시적 실패·복귀 뒤에도 과거가 그대로인가(독립 검토 지적) ----------
@pytest.mark.parametrize("acc", ["A", "C"])
def test_delist_exit_is_not_backdated_after_missing_bars(full, ledger, tmp_path, acc):
    """폐지 뒤 이틀은 일봉이 안 와 보유로 적었고, 사흘째에야 온 경우: 사흘째에 닫는다."""
    code = held_code(full, acc)
    for k, day in enumerate(DAYS[:5]):
        prev = tmp_path / f"p{k}"
        shutil.copytree(ledger, prev)
        out = run_day(ledger, day, listed=ALL - {code}, ends={code: DAY0}, fail=(code,) if k < 2 else ())
        check_past_kept(prev, ledger, acc, ([DAY0] + DAYS)[k])
        r = trades(ledger, acc).query("code == @code").iloc[0]
        assert r.status == "open" if k < 2 else (r.reason, r.exit_date) == ("delist", DAYS[2])
        assert bool(warns(out, acc, "상장폐지", code)) == (k == 2)
        assert not warns(out, "이전 기록과 다름") and not warns(out, "새로 생김")


def test_name_filtered_then_delisted_is_closed_when_it_really_leaves(full, ledger, tmp_path, monkeypatch):
    """이름 거름으로 먼저 빠지고 상장목록에는 남아 있으면 폐지가 아니다. 나중에 폐지되면 그날 닫는다."""
    code = held_code(full, "A")
    real = daily.common_stocks
    monkeypatch.setattr(daily, "common_stocks", lambda lst: real(lst)[lambda d: d.Code != code].reset_index(drop=True))
    for k, day in enumerate(DAYS[:5]):
        prev = tmp_path / f"p{k}"
        shutil.copytree(ledger, prev)
        run_day(ledger, day, listed=ALL if k < 3 else ALL - {code}, ends={code: DAY0})
        check_past_kept(prev, ledger, "A", ([DAY0] + DAYS)[k])
        r = trades(ledger).query("code == @code").iloc[0]
        assert r.status == "open" if k < 3 else (r.reason, r.exit_date) == ("delist", DAYS[3])


@pytest.mark.parametrize("acc", ["A", "C"])
def test_recorded_delist_exit_stays_when_the_stock_reappears(full, ledger, tmp_path, acc):
    code = held_code(full, acc)
    run_day(ledger, DAYS[0], listed=ALL - {code}, ends={code: DAY0})
    for k, kw in enumerate([{}, {"listed": ALL - {code}, "ends": {code: DAYS[1]}}, {}], start=1):
        prev = tmp_path / f"p{k}"
        shutil.copytree(ledger, prev)
        out = run_day(ledger, DAYS[k], **kw)
        check_past_kept(prev, ledger, acc, DAYS[k - 1])
        r = trades(ledger, acc).query("code == @code").iloc[0]
        assert (r.reason, r.exit_date) == ("delist", DAYS[0]) and not warns(out, "상장폐지")


@pytest.mark.parametrize("acc", ["A", "C"])
def test_signals_while_off_the_list_stay_unused_after_return(full, ledger, tmp_path, acc):
    end = trades(full[DAYS[-1]], acc)
    new = sorted(set(end[(end.entry_date > DAY0) & (end.entry_date < DAYS[-1])].code))
    assert new
    for k, day in enumerate(DAYS):
        back = k == len(DAYS) - 1
        prev = tmp_path / f"p{k}"
        shutil.copytree(ledger, prev)
        out = run_day(ledger, day, listed=ALL if back else ALL - set(new))
        check_past_kept(prev, ledger, acc, ([DAY0] + DAYS)[k])
        assert not warns(out, "새로 생김")
    assert records.read_gaps(ledger) == {c: [(DAY0, DAYS[-1])] for c in new}
    t = trades(ledger, acc)
    assert not len(t[t.code.isin(new) & (t.entry_date > DAY0) & (t.entry_date < DAYS[-1])])


def test_force_rerun_of_the_delisting_day_gives_the_same_ledger(full, ledger, monkeypatch):
    code = held_code(full, "A")
    kw = dict(listed=ALL - {code}, ends={code: DAY0})
    run_day(ledger, DAY1, **kw)
    files = ["A/trades.csv", "A/nav.csv", "C/trades.csv", "C/nav.csv", "universe.csv"]
    before = [(ledger / f).read_text(encoding="utf-8") for f in files]
    real = daily.run
    monkeypatch.setattr(daily, "run", lambda led, site, force, *a, **k: real(led, site, True, *a, **k))
    assert run_day(ledger, DAY1, **kw)["status"] == "processed"
    assert [(ledger / f).read_text(encoding="utf-8") for f in files] == before


def test_recorded_trade_takes_its_slot_before_same_day_candidates():
    from minervini.portfolio import replay
    from minervini.trades import Trade
    rec = records.RecordedTrade("A", "R", 0, 0, 100.0, float("nan"), True, amount=1234.0, rec_ret=0.1)
    others = [Trade("A", str(i), 0, 0, 100.0, 99.0, True) for i in range(K.MAX_POS)]
    pos = replay(others + [rec], 0).positions
    assert len(pos) == K.MAX_POS and pos[0].trade is rec and pos[0].amount == 1234.0


# ---------- 이전 기록과 비교 ----------
def row(code, status, entry, exit_="", ret="0.1"):
    return {"code": code, "name": "이름" + code, "status": status, "entry_date": entry, "exit_date": exit_, "ret": ret}


def test_compare_previous_finds_each_kind_of_difference():
    old = [row("1", "open", "2026-12-01"), row("2", "closed", "2026-12-01", "2026-12-03"),
           row("3", "closed", "2026-12-01", "2026-12-03"), row("4", "open", "2026-12-01"), row("5", "open", "2026-12-01")]
    closed = [row("3", "closed", "2026-12-01", "2026-12-03", 0.2),      # 수익률이 바뀜
              row("4", "closed", "2026-12-01", "2026-12-02", 0.1),      # 보유였는데 과거로 소급 청산
              row("5", "closed", "2026-12-01", "2026-12-07", 0.1),      # 빠진 날 사이의 정상 청산
              row("6", "closed", "2026-12-02", "2026-12-03", 0.1)]      # 없던 과거 진입
    d = records.compare_previous(old, closed, [row("7", "open", "2026-12-07")], "2026-12-04", "2026-12-08")
    assert {k: [c for c, _ in v] for k, v in d.items()} == \
        {"lost_open": ["1"], "lost_closed": ["2"], "changed": ["3", "4"], "added": ["6"]}


def test_compare_previous_ignores_rounding_of_recorded_return():
    ret = 0.17095003                                                   # 장부에는 0.17095로 적힌다. 4자리로는 0.1709와 0.1710으로 갈린다
    old = [row("1", "closed", "2026-12-01", "2026-12-03", str(round(ret, 6)))]
    new = [row("1", "closed", "2026-12-01", "2026-12-03", ret)]
    assert f"{float(old[0]['ret']):.4f}" != f"{ret:.4f}"
    assert not any(records.compare_previous(old, new, [], "2026-12-04", "2026-12-07").values())


def test_lost_holding_is_reported_with_its_cause(full, ledger, monkeypatch):
    """상장 중인 보유 종목의 과거 가격이 고쳐져 신호가 없어지면: 거래는 다시 계산하되 사라졌다고 알린다."""
    code = held_code(full, "A")
    entry = trades(ledger).query("code == @code").entry_date.iloc[0]
    f = FRAMES[code].copy()
    f.loc[entry, "Volume"] = 1
    monkeypatch.setitem(FRAMES, code, f)
    w = warns(run_day(ledger, DAY1), "A 계좌", "보유 거래가 장부에서 사라짐", code)
    assert len(w) == 1 and "가격 데이터 수정" in w[0]
    assert "못 받은" not in w[0] and "상장목록" not in w[0]             # 아닌 원인은 말하지 않는다


def test_difference_warning_names_known_causes():
    d = {"lost_open": [("000010", "가")], "lost_closed": [], "changed": [], "added": []}
    assert "상장목록에서 빠진" in daily.difference_warnings("A", d, {"000010": "2026-12-01"}, 0)[0]
    assert "3개" in daily.difference_warnings("A", d, {}, 3)[0]


def test_recorded_half_trade_last_price_roundtrip():
    r = {"code": "1", "status": "open", "entry_date": "2026-12-01", "entry_px": "100", "amount": "10", "half": "True",
         "ret": str(0.5 * K.TAKE_HALF + 0.5 * 0.2 - K.COST), "exit_date": "", "exit_px": "", "pnl": "", "reason": ""}
    t = records._recorded("A", r, ["2026-12-01", "2026-12-02"])
    assert t.last_px == pytest.approx(120) and t.stop == 100
    assert np.isnan(t.rs) and t.ret is None
