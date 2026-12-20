# R1 상장폐지 출처 접속 시험 원자료 (2026-12-20)

## 상장폐지 목록 출처
- fdr_stocklisting: `{"ok": true, "rows": 4240, "sec": 0.6, "cols": ["Unnamed: 0", "Symbol", "Name", "Market", "SecuGroup", "Kind", "ListingDate", "DelistingDate", "Reason", "ArrantEnforceDate", "ArrantEndDate", "Industry", "ParValue", "ListingShares", "ToSymbol", "ToName"]}`
- github_cache: `{"ok": true, "file_date": "2026-12-19", "rows": 4240, "cols": ["Unnamed: 0", "Symbol", "Name", "Market", "SecuGroup", "Kind", "ListingDate", "DelistingDate", "Reason", "ArrantEnforceDate", "ArrantEndDate", "Industry", "ParValue", "ListingShares", "ToSymbol", "ToName"]}`
- krx_direct_MDCSTAT23801: `{"ok": false, "error": "ReadTimeout: HTTPSConnectionPool(host='data.krx.co.kr', port=443): Read timed out. (read timeout=20)", "json": false}`
- kind_delcompany: `{"ok": true, "status": 200, "len": 446314, "head": "\r \r \r \r \r \r \r \r <!-- 게시판 start -->\r <section class=\"scrarea type-00\">\r \t<table class=\"list type-00 tmt30\" summary=\"번호, 회사명, 폐지일자, 폐지사유, 비고\">\r \t\t<caption>목록</cap", "tr_count": 689, "rows": 688, "cols": ["Unnamed: 0", "Unnamed: 1", "Unnamed: 2", "Unnamed: 3", "Unnamed: 4"], "sample": [["688", "솔루믹스", "2026-12-09", "'24사업연도 및 '25`

- 2016년 이후 보통주 상장폐지: `{"n_2016_on_common": 457, "by_cat": {"부실·관리종목": 201, "합병·주식교환": 139, "기타": 86, "자진(신청)": 31}, "by_year": {"2016": 18, "2017": 31, "2018": 38, "2019": 15, "2020": 31, "2021": 37, "2022": 40, "2023": 38, "2024": 52, "2025": 71, "2026": 86}, "reason_top": {"기업의 계속성 및 경영의 투명성 등을 종합적으로 고려하여 상장폐지기준에 해당한다고 결정": 53, "피흡수합병(스팩소멸합병)": 53, "상장예비심사 청구서 미제출로 관리종목 지정 후 1개월 이내 동 사유 미해소": 51, "지주회사(최대주주등)의 완전자회사화 등": 30, "피흡수합병": 29, "해산 사유 발생": 23, "합병상장예비심사신청서 미제출로 관리종목 지정 후 1개월 이내 동 사유 미해소": 22, "상장예비심사 청구서 미제출로 관리종목 지정 후 1개월 이내 동사유 미해소": 21, "상장예비심사신청서 미제출 등으로 관리종목으로 지정된 날부터 1개월 이내 동 사유 미해소": 20, "감사의견 거절(감사범위 제한)": 15, "감사의견 거절(감사범위 제한 및 계속기업 존속능력에 대한 불확실성)": 13, "타법인의 완전자회사로 편입": 11, "감사의견 의견거절 2년 계속": 10, "감사의견거절(감사범위 제한)": 9, "감사의견 거절(감사범위 제한 및 계속기업 존속능력 불확실성)": 7}}`

## 표본(상장폐지)

| 코드 | 이름 | 폐지일 | 분류 | 사유 | 네이버 sise 행 | siseJson 행 | KRX-DELISTING 행 | marcap 행 | marcap 마지막→폐지일(일) | 네이버 vs marcap수정 일치 |
|---|---|---|---|---|---|---|---|---|---|---|
| 111610 | 승화프리텍 | 2016-01-25 | 기타 | 기업의 계속성, 경영의 투명성 또는 그 밖에 코스닥시장의 건전성 등을 종합적으로 고려하여 상장폐지 기준에 해 | 1500 | 263 | ChunkedEncodingError: ('Connection broken: IncompleteRead(0 bytes read, 987295 more expected)', IncompleteRead(0 bytes read, 987295 more expected)) | 0 (~) |  |  |
| 298870 | 우리벤처파트너스 | 2023-08-28 | 기타 | 타법인의 완전자회사로 편입 | 419 | 419 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 290380 | 대유 | 2025-08-21 | 기타 | 기업의 계속성 및 경영의 투명성 등을 종합적으로 고려하여 상장폐지기준에 해당한다고 결정 | 1725 | 1725 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 005110 | 한창 | 2026-10-15 | 기타 | 기업의 계속성, 경영의 투명성 및 기타 공익과 투자자 보호 등을 종합적으로 고려하여 상장폐지 기준에 해당한다 | 3000 | 2890 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 003940 | 삼양제넥스 | 2016-01-21 | 부실·관리종목 | 해산 사유 발생 | 3000 | 261 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 232330 | SK3호스팩 | 2019-08-30 | 부실·관리종목 | 상장예비심사 청구서 미제출로 관리종목 지정 후 1개월 이내 동 사유 미해소 | 683 | 683 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 126870 | 뉴로스 | 2022-10-26 | 부실·관리종목 | 감사의견 거절(감사범위 제한 및 계속기업 존속능력 불확실성) | 2632 | 1922 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 046070 | 코다코 | 2026-09-21 | 부실·관리종목 | 감사의견 거절(감사범위 제한 및 계속기업 존속능력 불확실성) | 3000 | 2876 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 008020 | 경남에너지 | 2016-05-19 | 자진(신청) | 신청에 의한 상장폐지 | 3000 | 339 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 335890 | 비올 | 2025-12-10 | 자진(신청) | 상장폐지 신청('25.11.06) | 1478 | 1478 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 467930 | IBKS제23호스팩 | 2026-07-28 | 자진(신청) | 상장예비심사신청서 미제출 등으로 관리종목으로 지정된 날부터 1개월 이내 동 사유 미해소 | 628 | 628 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 474490 | 유안타제16호스팩 | 2026-12-08 | 자진(신청) | 상장예비심사신청서 미제출 등으로 관리종목으로 지정된 날부터 1개월 이내 동 사유 미해소 | 632 | 632 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 158380 | 삼목강업 | 2016-04-21 | 합병·주식교환 | 피흡수합병 | 731 | 321 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 396770 | 엔에이치스팩22호 | 2023-04-28 | 합병·주식교환 | 피흡수합병(스팩소멸합병) | 332 | 332 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 457390 | 대신밸런스제15호스팩 | 2025-05-15 | 합병·주식교환 | 피흡수합병(스팩소멸합병) | 412 | 412 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 475250 | 하나33호스팩 | 2026-12-01 | 합병·주식교환 | 합병상장예비심사신청서 미제출로 관리종목 지정 후 1개월 이내 동 사유 미해소 | 632 | 632 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 117930 | 한진해운(2017 파산) | 2017-03-07 | 부실·관리종목 | 해산 사유 발생 | 1778 | 537 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 036490 | SK머티리얼즈(2021 합병) | 2021-12-27 | 합병·주식교환 | 피흡수합병 | 3000 | 1719 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 091990 | 셀트리온헬스케어(2024 합병) | 2024-01-12 | 합병·주식교환 | 피흡수합병 | 1587 | 1587 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 048260 | 오스템임플란트(2023 자진) | 2023-08-14 | 자진(신청) | 상장폐지 신청('23.06.28) | 3000 | 2122 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 000060 | 메리츠화재(2023 주식교환) | 2023-02-21 | 합병·주식교환 | 지주회사(최대주주등)의 완전자회사화 등 | 3000 | 2003 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 008560 | 메리츠증권(2023 주식교환) | 2023-04-25 | 합병·주식교환 | 지주회사(최대주주등)의 완전자회사화 등 | 3000 | 2047 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |
| 103130 | 웅진에너지(2020 폐지) | 2020-06-01 | 부실·관리종목 | 감사의견 의견거절 2년 계속 | 2445 | 1328 | JSONDecodeError: Expecting value: line 1 column 1 (char 0) | 0 (~) |  |  |

## 기준 종목(현재 상장) 수정주가 비교

| 코드 | 이름 | 네이버 행 | 네이버 vs marcap 원주가 | 네이버 vs marcap 수정(계산) | 거래량(수정) | 수정 사건 |
|---|---|---|---|---|---|---|
| 005930 | 삼성전자(2018 50:1 분할) | 3000 | None | None | None | None |
| 035720 | 카카오(2021 5:1 분할) | 3000 | None | None | None | None |
| 086520 | 에코프로(2024 5:1 분할) | 3000 | None | None | None | None |
| 247540 | 에코프로비엠(무상증자) | 1916 | None | None | None | None |
| 000660 | SK하이닉스 | 3000 | None | None | None | None |
| 006400 | 삼성SDI(유상증자) | 3000 | None | None | None | None |

## marcap

```
{}
```

## 약관·robots

```
{
 "FinanceData/marcap": {
  "ok": false,
  "status": 404,
  "len": 118,
  "head": "{\"message\":\"Not Found\",\"documentation_url\":\"https://docs.github.com/rest/repos/repos#get-a-repository\",\"status\":\"404\"}"
 },
 "FinanceData/fdr_krx_data_cache": {
  "license": null,
  "pushed_at": "2026-12-18T20:17:45Z"
 },
 "FinanceData/FinanceDataReader": {
  "license": "MIT",
  "pushed_at": "2026-12-10T08:20:57Z"
 },
 "robots https://fchart.stock.naver.com": "User-agent: *\nDisallow: /",
 "robots https://api.finance.naver.com": "User-agent: *\nDisallow: /",
 "robots https://finance.naver.com": "User-agent: *\nDisallow: /\n",
 "robots https://data.krx.co.kr": {
  "ok": false,
  "status": 404,
  "len": 148,
  "head": "<!DOCTYPE HTML PUBLIC \"-//IETF//DTD HTML 2.0//EN\"> <HTML><HEAD> <TITLE> 404 Not Found </TITLE> </HEAD><BODY> <H1>Not Found</H1> <HR> </BODY></HTML> "
 },
 "robots https://kind.krx.co.kr": "<br>\r\n<br>\r\n<center>\r\n<h2>\r\nThe request / response that are contrary to the Web firewall security policies have been blocked.\r\n</h2>\r\n<table>\r\n<tr>\r\n<td>Detect time</td>\r\n<td></td>\r\n</tr>\r\n<tr>\r\n<td>Detect client IP</td>\r\n<td></td>\r\n</tr>\r\n<tr>\r\n<td>Detect URL</td>\r\n<td></td>\r\n</tr>\r\n</table>\r\n</cen"
}
```
