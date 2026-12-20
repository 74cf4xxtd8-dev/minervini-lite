# trend-following (추세추종)

> 2026-12 저장소 이름을 `minervini-lite`에서 `trend-following`으로 바꿨다(D-T6, 이슈 #13). 코드 폴더 `minervini/`는 그대로다.

국내주식 돌파매매 전략의 **모의 운영** 저장소입니다. 실자금은 쓰지 않습니다(PAPER, 0원).

- 평일 장 마감 후 GitHub Actions가 하루 한 번 일봉을 모아 신호를 계산하고, 모의 체결과 현황 페이지를 갱신합니다.
- 모의 단계에서는 증권사 API를 호출하지 않습니다. 체결은 일봉으로 재현합니다.
- 현황 페이지: https://74cf4xxtd8-dev.github.io/trend-following/ (모의 시작 2026-12-01)
- 운영 규칙: [CLAUDE.md](CLAUDE.md) · 계획: [docs/plan.md](docs/plan.md) · 결정 기록: [docs/decisions/](docs/decisions/)
- 사업관리: [Concept.md](Concept.md) · [설계서](docs/design/design.md) · [ToDo.md](ToDo.md) · [pm/](pm/) (상태 `pm/status.yaml`, 결정 `pm/decisions.md`)

## 진행 상황
| 단계 | 내용 | 상태 |
|---|---|---|
| C0 | 저장소 만들기 | 완료 |
| C1 | Actions에서 데이터 수집 시험 | 완료(2026-11-30): 보통주 2,531종목 2년 일봉 8.9분, 실패 0 |
| C2 | 과거 일봉 씨앗 | C3 첫 실행에서 Actions가 직접 수집(노트북 불필요) |
| C3 | 엔진 + 현황 페이지 | 진행 중: 백테스트 재현 확인, 모의 계좌 A(돌파일 종가)·C(돌파 자동매수) |
| C4 | 기존 PC 봇과 2주 병행 후 전환 | 대기 |
| C5 | 모의 3개월 보고 | 대기 |

이 저장소의 내용은 투자 권유가 아닙니다.
