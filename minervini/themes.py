"""네이버 금융 테마 구성 종목 수집(그룹액션용, docs/strategy/group_action.md).

- 테마 목록: https://finance.naver.com/sise/theme.naver?&page=N
- 테마 구성: https://finance.naver.com/sise/sise_group_detail.naver?type=theme&no=<번호>
요청 사이에 쉬어 가며(기본 0.3초) 하루 한 번만 받는다.

사용:
    python -m minervini.themes --probe          # 접속 시험: 개수·소요 시간·표본 출력
    python -m minervini.themes --out x.csv      # 스냅샷 저장(theme_no, theme, code)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time

import pandas as pd

BASE = "https://finance.naver.com"
HEADERS = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/124.0 Safari/537.36", "Referer": "https://finance.naver.com/sise/theme.naver"}

THEME_LINK_RE = re.compile(r'sise_group_detail\.naver\?type=theme&(?:amp;)?no=(\d+)"[^>]*>([^<]+)</a>')
MEMBER_TABLE_RE = re.compile(r'<table[^>]*class="type_5"[^>]*>(.*?)</table>', re.S)
CODE_RE = re.compile(r'/item/main\.naver\?code=(\d{6})')


def _get(url: str, session=None) -> str:
    import requests
    s = session or requests
    r = s.get(url, headers=HEADERS, timeout=20)
    r.raise_for_status()
    r.encoding = "euc-kr"
    return r.text


def parse_theme_list(html: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for no, name in THEME_LINK_RE.findall(html):
        out.setdefault(no, name.strip())
    return out


def parse_members(html: str) -> tuple[list[str], bool]:
    """구성 종목 코드와, 구성 표(type_5)를 찾았는지 여부."""
    m = MEMBER_TABLE_RE.search(html)
    section = m.group(1) if m else html
    return sorted(set(CODE_RE.findall(section))), m is not None


def theme_list(max_pages: int = 15, pause: float = 0.3, get=_get) -> dict[str, str]:
    out: dict[str, str] = {}
    for page in range(1, max_pages + 1):
        found = parse_theme_list(get(f"{BASE}/sise/theme.naver?&page={page}"))
        new = {k: v for k, v in found.items() if k not in out}
        if not new:
            break
        out.update(new)
        time.sleep(pause)
    return out


def snapshot(pause: float = 0.3, get=_get, limit: int | None = None) -> tuple[pd.DataFrame, dict]:
    t0 = time.time()
    themes = theme_list(pause=pause, get=get)
    rows, no_table, failed = [], 0, {}
    for k, (no, name) in enumerate(themes.items()):
        if limit is not None and k >= limit:
            break
        try:
            codes, has_table = parse_members(get(f"{BASE}/sise/sise_group_detail.naver?type=theme&no={no}"))
        except Exception as e:  # 한 테마 실패가 전체를 멈추지 않게
            failed[no] = f"{type(e).__name__}: {e}"
            continue
        no_table += 0 if has_table else 1
        rows += [(no, name, c) for c in codes]
        time.sleep(pause)
    df = pd.DataFrame(rows, columns=["theme_no", "theme", "code"])
    info = {"themes": len(themes), "fetched": df["theme_no"].nunique() if len(df) else 0, "rows": len(df),
            "no_member_table": no_table, "failed": len(failed), "failed_examples": dict(list(failed.items())[:3]),
            "seconds": round(time.time() - t0, 1)}
    return df, info


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    df, info = snapshot()
    if a.probe and info["themes"] == 0:
        try:   # 진단: 목록 페이지가 어떻게 생겼는지 일부만 보여 준다
            html = _get(f"{BASE}/sise/theme.naver?&page=1")
            i = html.find("sise_group_detail")
            info["debug_len"] = len(html)
            info["debug_title"] = (re.search(r"<title>(.*?)</title>", html, re.S) or [None, ""])[1].strip()[:80] \
                if re.search(r"<title>(.*?)</title>", html, re.S) else ""
            info["debug_snippet"] = html[max(0, i - 200): i + 300] if i >= 0 else html[:400]
            import requests
            raw = requests.get(f"{BASE}/sise/theme.naver?&page=1", headers=HEADERS, timeout=20).content.decode("utf-8", "replace")
            info["debug_utf8_title"] = (re.search(r"<title>(.*?)</title>", raw, re.S).group(1) if re.search(r"<title>(.*?)</title>", raw, re.S) else "")[:80]
            info["debug_api_urls"] = sorted(set(re.findall(r'https?://[a-z.\-]*naver\.com/[A-Za-z0-9_/\-.]*api[A-Za-z0-9_/\-.]*', raw)))[:30]
            info["debug_api_paths"] = sorted(set(re.findall(r'["\'](/(?:api|front-api)[A-Za-z0-9_/\-.{}]*)', raw)))[:30]
            for kw in ["2차전지", "보안", "themeNo", "themeCode", "groupNo", "theme"]:
                j = raw.find(kw)
                info[f"ctx_{kw}"] = raw[max(0, j - 150): j + 250] if j >= 0 else None
        except Exception as e:
            info["debug_error"] = f"{type(e).__name__}: {e}"
    if len(df):
        sizes = df.groupby("theme").size()
        info["members_min_median_max"] = [int(sizes.min()), float(sizes.median()), int(sizes.max())]
        info["unique_codes"] = int(df["code"].nunique())
        info["sample_themes"] = list(sizes.index[:5])
        sec = sizes[[("보안" in t) for t in sizes.index]]
        info["security_themes"] = {t: int(n) for t, n in sec.items()}
    print(json.dumps(info, ensure_ascii=False, indent=1))
    s = os.environ.get("GITHUB_STEP_SUMMARY")
    if s:
        with open(s, "a", encoding="utf-8") as fh:
            fh.write("## 네이버 테마 수집 시험\n```\n" + json.dumps(info, ensure_ascii=False, indent=1) + "\n```\n")
    if a.out:
        df.to_csv(a.out, index=False)
    ok = info["themes"] > 50 and info["rows"] > 1000 and info["failed"] <= max(3, info["themes"] // 20)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
