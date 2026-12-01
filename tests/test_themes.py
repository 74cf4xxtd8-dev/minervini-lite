from minervini import themes

LIST_HTML = """
<table class="type_7"><tr>
<td class="col_type1"><a href="/sise/sise_group_detail.naver?type=theme&no=536">2차전지(소재/부품)</a></td>
<td class="col_type1"><a href="/sise/sise_group_detail.naver?type=theme&amp;no=148">보안주(정보)</a></td>
<td class="col_type1"><a href="/sise/sise_group_detail.naver?type=theme&no=536">2차전지(소재/부품)</a></td>
</tr></table>
"""

DETAIL_HTML = """
<div class="aside"><a href="/item/main.naver?code=005930">삼성전자</a></div>
<table class="type_5" summary="테마별 종목">
<tr><td class="name"><a href="/item/main.naver?code=042510">라온시큐어</a></td></tr>
<tr><td class="name"><a href="/item/main.naver?code=053800">안랩</a></td></tr>
<tr><td class="name"><a href="/item/main.naver?code=042510">라온시큐어</a></td></tr>
</table>
"""


def test_parse_theme_list_dedup_and_amp():
    got = themes.parse_theme_list(LIST_HTML)
    assert got == {"536": "2차전지(소재/부품)", "148": "보안주(정보)"}


def test_parse_members_only_inside_table():
    codes, has_table = themes.parse_members(DETAIL_HTML)
    assert has_table and codes == ["042510", "053800"]       # 표 밖(사이드)의 005930은 빼기
    codes2, has2 = themes.parse_members('<a href="/item/main.naver?code=000660">x</a>')
    assert not has2 and codes2 == ["000660"]


def test_snapshot_with_fake_pages():
    pages = {1: LIST_HTML}

    def fake_get(url):
        if "theme.naver" in url:
            p = int(url.split("page=")[1])
            return pages.get(p, "")
        return DETAIL_HTML
    df, info = themes.snapshot(pause=0, get=fake_get)
    assert info["themes"] == 2 and info["rows"] == 4 and info["no_member_table"] == 0
    assert set(df.columns) == {"theme_no", "theme", "code"}
