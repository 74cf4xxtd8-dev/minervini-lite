"""현황 페이지(정적 HTML)와 텔레그램 요약 만들기."""
from __future__ import annotations

import html
import json

from minervini import config as K

REASON = {"stop": "손절", "breakeven": "본전 스톱", "ma50": "50일선 이탈", "time": "120일 경과",
          "entry_day_stop": "체결일 손절", "data_end": "데이터 끝", "delist": "상장폐지"}


def _pct(x, digits=1, sign=True):
    if x is None:
        return "-"
    return f"{x * 100:+.{digits}f}%" if sign else f"{x * 100:.{digits}f}%"


def _won(x):
    return "-" if x is None else f"{x:,.0f}"


def _px(x):
    return "-" if x is None else f"{x:,.0f}"


def _table(headers, rows, empty="없음"):
    if not rows:
        return f'<p class="muted">{empty}</p>'
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


def _nav_svg(series: dict) -> str:
    """series: {'A': [(date, nav)], 'C': [...]} → 100 기준 선 그래프."""
    pts = {k: v for k, v in series.items() if v}
    if not pts or max(len(v) for v in pts.values()) < 2:
        return '<p class="muted">모의 기록이 2일 이상 쌓이면 그래프가 나타납니다.</p>'
    W, H, P = 640, 220, 32
    allv = [nav / K.CAPITAL * 100 for v in pts.values() for _, nav in v]
    lo, hi = min(allv + [100]), max(allv + [100])
    if hi - lo < 1:
        lo, hi = lo - 0.5, hi + 0.5
    n = max(len(v) for v in pts.values())

    def xy(i, val):
        x = P + (W - 2 * P) * (i / max(1, n - 1))
        y = H - P - (H - 2 * P) * ((val - lo) / (hi - lo))
        return f"{x:.1f},{y:.1f}"
    colors = {"A": "#2563eb", "C": "#d97706"}
    lines = []
    for k, v in pts.items():
        path = " ".join(xy(i, nav / K.CAPITAL * 100) for i, (_, nav) in enumerate(v))
        lines.append(f'<polyline fill="none" stroke="{colors.get(k, "#555")}" stroke-width="2" points="{path}"/>')
    y100 = H - P - (H - 2 * P) * ((100 - lo) / (hi - lo))
    first = next(iter(pts.values()))[0][0]
    last = max(pts.values(), key=len)[-1][0]
    legend = " · ".join(f'<span style="color:{colors.get(k)}">■</span> {k}' for k in pts)
    return (f'<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="계좌 평가액 추이">'
            f'<line x1="{P}" x2="{W - P}" y1="{y100:.1f}" y2="{y100:.1f}" stroke="#bbb" stroke-dasharray="4 4"/>'
            f'<text x="{P}" y="{H - 8}" class="ax">{first}</text>'
            f'<text x="{W - P}" y="{H - 8}" class="ax" text-anchor="end">{last}</text>'
            f'<text x="4" y="{P}" class="ax">{hi:.1f}</text><text x="4" y="{H - P}" class="ax">{lo:.1f}</text>'
            + "".join(lines) + f'</svg><p class="muted">기준금액 100 = {K.CAPITAL:,.0f}원 · {legend}</p>')


CSS = """
body{font-family:-apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo','Malgun Gothic',sans-serif;margin:0;background:#f6f7f9;color:#1f2328}
main{max-width:980px;margin:0 auto;padding:16px}
h1{font-size:1.35rem;margin:.2rem 0}h2{font-size:1.05rem;margin:1.6rem 0 .5rem}
.muted{color:#6b7280;font-size:.88rem}.badge{display:inline-block;padding:2px 8px;border-radius:10px;font-size:.8rem;font-weight:600}
.open{background:#dcfce7;color:#166534}.closed{background:#fee2e2;color:#991b1b}.warn{background:#fef3c7;color:#92400e;padding:8px 12px;border-radius:8px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px 14px}
.card .big{font-size:1.4rem;font-weight:700}.kv{display:flex;justify-content:space-between;font-size:.9rem;padding:2px 0}
.tw{overflow-x:auto}table{border-collapse:collapse;width:100%;background:#fff;font-size:.86rem}
th,td{border-bottom:1px solid #eef0f3;padding:6px 8px;text-align:right;white-space:nowrap}th{background:#f3f4f6}
td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){text-align:left}
.chart{width:100%;height:auto;background:#fff;border:1px solid #e5e7eb;border-radius:10px}.ax{font-size:11px;fill:#6b7280}
.pos{color:#b91c1c}.neg{color:#1d4ed8}
"""


def _colored(x):
    if x is None:
        return "-"
    cls = "pos" if x > 0 else ("neg" if x < 0 else "")
    return f'<span class="{cls}">{_pct(x)}</span>'


def short_sector(name: str, width: int = 14) -> str:
    """텔레그램용 짧은 업종명. 예: '소프트웨어 개발 및 공급업' → '소프트웨어 개발'."""
    for suf in (" 및 공급업", " 제조업", " 서비스업", " 도매업", " 소매업"):
        if name.endswith(suf) and len(name) > len(suf) + 1:
            name = name[: -len(suf)]
            break
    return name if len(name) <= width else name[:width].rstrip(" ,") + "…"


def _gtag(ctx: dict, code: str) -> tuple[str, str]:
    """종목의 (업종, 그룹 표시). 예: ('소프트웨어 개발 및 공급업', '2위·자매 4·과열')."""
    t = ctx.get("groups", {}).get("tags", {}).get(code)
    if not t:
        return "-", "-"
    bits = []
    if t.get("sector_rank"):
        bits.append(f"{t['sector_rank']}위")
    if t.get("peer_nh10") is not None:
        bits.append(f"자매 {t['peer_nh10']}")
    if t.get("crowded"):
        bits.append("과열")
    return html.escape(str(t.get("sector") or "-")), html.escape("·".join(bits) or "-")


def _group_section(ctx: dict) -> str:
    g = ctx.get("groups") or {}
    note = ("<p class='muted'>기록용 — 매수·매도 판단에 쓰지 않습니다. 업종 = KRX 업종명. "
            "신고가 = 최근 10거래일에 52주 고가를 종가로 넘은 유동성 종목. "
            "돌파 순서 = 최근 게이트 열림" + (f"({html.escape(g['cycle_start'])})" if g.get("cycle_start") else "")
            + " 뒤 신고가 2건에 먼저 도달한 순서. 과열 = 자매 20종목 중 6+ 또는 업종 25%+가 신고가"
            "(시험에서 과열 그룹의 거래당 성과가 낮았음).</p>")
    rows = [[str(r["rank"]) if r.get("rank") else "-", html.escape(r["sector"]), str(r["members"]),
             f"{r['nh10']} ({r['frac'] * 100:.0f}%)", str(r["setups"]),
             _colored(r["rel20"]) if r.get("rel20") is not None else "-",
             str(r["order"]) if r.get("order") else "-"] for r in g.get("board", [])[:10]]
    err = f"<p class='warn'>{html.escape(g['error'])}</p>" if g.get("error") else ""
    return ("<h2>그룹 현황(주도 업종 후보)</h2>" + err + note
            + _table(["순위", "업종", "유동성 종목", "최근 10일 신고가", "C 셋업", "20일 시장 대비", "돌파 순서"], rows,
                     "신고가 업종 없음"))


def build_html(ctx: dict) -> str:
    d = ctx["as_of"]
    g = ctx["gate"]
    parts = [f"<!doctype html><html lang='ko'><head><meta charset='utf-8'>"
             f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
             f"<title>trend-following 모의 운영 현황</title><style>{CSS}</style></head><body><main>",
             f"<h1>trend-following 모의 운영 현황</h1>",
             f"<p class='muted'>기준일 {d} 종가 · 갱신 {html.escape(ctx['generated'])} · "
             f"모의(PAPER) · 실자금 0원 · 모의 시작 {K.PAPER_START}</p>"]
    for w in ctx.get("warnings", []):
        parts.append(f"<p class='warn'>{html.escape(w)}</p>")

    gate_badge = "<span class='badge open'>열림</span>" if g["open"] else "<span class='badge closed'>닫힘</span>"
    ftd_rows = "".join(
        f"<div class='kv'><span>{html.escape(name)} FTD</span><span>"
        + ("조정 중" + (f" · 반등 {s['rally_day']}일째" if s.get("rally_day") else "") if s["in_correction"]
           else f"상승 추세 · 최근 FTD {s['last_ftd'] or '-'}")
        + "</span></div>" for name, s in ctx["ftd"].items())
    parts.append("<div class='cards'>")
    parts.append(
        f"<div class='card'><div class='muted'>시장 게이트(신규 진입 조건)</div><div class='big'>{gate_badge}</div>"
        f"<div class='kv'><span>RS 80+ 신고가 비율</span><span>{g['nh_pct']:.1f}% / 기준 {K.GATE_NH_PCT:.0f}%</span></div>"
        f"<div class='kv'><span>20일선 위 종목 비율</span><span>{g['breadth'] * 100:.1f}% / 기준 {K.GATE_BREADTH * 100:.0f}%</span></div>"
        f"{ftd_rows}<div class='muted'>FTD는 기록용(진입 판단에 쓰지 않음)</div></div>")
    for acc, a in ctx["accounts"].items():
        parts.append(
            f"<div class='card'><div class='muted'>{acc} · {html.escape(K.ACCOUNTS[acc])}</div>"
            f"<div class='big'>{_won(a['nav'])}원</div>"
            f"<div class='kv'><span>누적 수익률</span><span>{_colored(a['total_ret'])}</span></div>"
            f"<div class='kv'><span>최대 낙폭</span><span>{_pct(a['mdd'])}</span></div>"
            f"<div class='kv'><span>보유 / 노출</span><span>{a['n_open']}종목 / {_pct(a['exposure'], sign=False)}</span></div>"
            f"<div class='kv'><span>청산 / 승률</span><span>{a['n_closed']}건 / {_pct(a['win_rate'], sign=False)}</span></div>"
            f"<div class='kv'><span>다음 진입 크기</span><span>{a['next_size'] * 100:.1f}%</span></div></div>")
    parts.append("</div>")

    parts.append("<h2>계좌 평가액 추이</h2>" + _nav_svg(ctx["nav_series"]))

    parts.append(f"<h2>오늘({d}) 일어난 일</h2>")
    ev_rows = [[html.escape(e["account"]), html.escape(e["name"]), html.escape(e["code"]), html.escape(e["what"]),
                _px(e.get("price")), _colored(e.get("ret"))] for e in ctx["events"]]
    parts.append(_table(["계좌", "종목", "코드", "내용", "가격", "수익률"], ev_rows, "신규 진입·청산 없음"))

    sig_rows = [[html.escape(s["name"]), html.escape(s["code"]), _px(s["close"]), f"{s['rs']:.0f}",
                 "진입" if s["taken"] else html.escape(s["skip"]), *_gtag(ctx, s["code"])] for s in ctx["a_signals"]]
    parts.append("<h2>A: 오늘 돌파 신호(종가 진입)</h2>"
                 + _table(["종목", "코드", "종가", "RS", "처리", "업종", "그룹(기록용)"], sig_rows, "오늘 신호 없음"))

    orders = ctx["c_orders"]
    status = "활성" if g["open"] else "비활성(게이트 닫힘 — 참고용)"
    o_rows = [[html.escape(o["name"]), html.escape(o["code"]), _px(o["close"]), _px(o["pivot"]), _px(o["limit"]),
               f"{o['gap_to_pivot'] * 100:.1f}%", f"{o['rs']:.0f}", *_gtag(ctx, o["code"])] for o in orders]
    parts.append(f"<h2>C: 다음 거래일 돌파 자동매수 주문 — {status}</h2>"
                 "<p class='muted'>장중 고가가 피봇 이상이면 max(시가, 피봇)에 체결. 시가가 피봇 +0.5% 위면 미체결.</p>"
                 + _table(["종목", "코드", "종가", "피봇", "체결 상한", "피봇까지", "RS", "업종", "그룹(기록용)"], o_rows,
                          "주문 대상 없음"))
    parts.append(_group_section(ctx))

    for acc, a in ctx["accounts"].items():
        h_rows = [[html.escape(p["name"]), html.escape(p["code"]), p["entry_date"], _px(p["entry_px"]), _px(p["last_px"]),
                   _colored(p["mark"]), "예" if p["half"] else "-", _px(p["stop"]), str(p["days"]), _won(p["amount"]),
                   _gtag(ctx, p["code"])[0]]
                  for p in a["holdings"]]
        parts.append(f"<h2>{acc} 보유 종목</h2>" + _table(
            ["종목", "코드", "진입일", "진입가", "현재가", "평가", "절반 익절", "손절가", "보유일", "금액", "업종"], h_rows,
            "보유 없음"))
        c_rows = [[html.escape(t["name"]), html.escape(t["code"]), t["entry_date"], t["exit_date"],
                   _colored(t["ret"]), html.escape(REASON.get(t["reason"], t["reason"])), _won(t["pnl"])]
                  for t in a["recent_closed"]]
        parts.append(f"<h2>{acc} 최근 청산</h2>" + _table(["종목", "코드", "진입일", "청산일", "수익률", "사유", "손익"], c_rows, "청산 없음"))

    gh_rows = [[r["date"], f"{r['nh_pct']:.1f}%", f"{r['breadth'] * 100:.1f}%", "열림" if r["open"] else "닫힘"]
               for r in ctx["gate_history"]]
    parts.append("<h2>시장 게이트 최근 20거래일</h2>" + _table(["날짜", "신고가 비율", "20일선 위", "게이트"], gh_rows))

    parts.append("<p class='muted' style='margin-top:2rem'>규칙: <a href='https://github.com/74cf4xxtd8-dev/trend-following/blob/main/docs/plan.md'>계획</a> · "
                 "<a href='https://github.com/74cf4xxtd8-dev/trend-following/tree/main/docs/decisions'>결정 기록</a> · "
                 "데이터: FinanceDataReader(네이버 일봉, KRX 목록 캐시) · 투자 권유가 아닙니다.</p>")
    parts.append("</main></body></html>")
    return "".join(parts)


def telegram_text(ctx: dict, page_url: str) -> str:
    g = ctx["gate"]
    lines = [f"[trend-following 모의] {ctx['as_of']}",
             f"게이트 {'열림' if g['open'] else '닫힘'} (신고가 {g['nh_pct']:.1f}%/{K.GATE_NH_PCT:.0f}%, "
             f"20일선 위 {g['breadth'] * 100:.0f}%/{K.GATE_BREADTH * 100:.0f}%)"]
    for acc, a in ctx["accounts"].items():
        n_new = sum(1 for e in ctx["events"] if e["account"] == acc and e["kind"] == "entry")
        n_exit = sum(1 for e in ctx["events"] if e["account"] == acc and e["kind"] == "exit")
        lines.append(f"{acc}: 신규 {n_new} · 청산 {n_exit} · 보유 {a['n_open']} · "
                     f"평가 {a['nav'] / 1e6:,.1f}백만 ({_pct(a['total_ret'])})")
    lines.append(f"내일 C 주문 {len(ctx['c_orders'])}건 ({'활성' if g['open'] else '비활성'})")
    board = (ctx.get("groups") or {}).get("board", [])
    if board:
        top = [f"{short_sector(r['sector'])} {r['nh10']}" for r in board[:4] if r.get("rank") and r["nh10"] >= 2]
        lines.append("신고가 많은 업종(기록용): " + (", ".join(top) if top else "2종목 이상인 업종 없음"))
    for w in ctx.get("warnings", []):
        lines.append(f"⚠ {w}")
    lines.append(page_url)
    return "\n".join(lines)


def dumps(ctx: dict) -> str:
    return json.dumps(ctx, ensure_ascii=False, indent=1, default=str)
