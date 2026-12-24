# PR 전후 비교 (기준일 2026-12-24, 자동 생성)

## 최신 장부 위에서 같은 날 다시 계산

- 상태: main processed, PR processed (시작 장부 2026-12-24)
- 바로 다시 돌리면: main already_done, PR already_done
- 대상 종목: main 2538, PR 2538 · PR의 universe.csv: {'rows': 2538, 'left': 0, 'gaps': 0}
- 경고: main ['종목 목록: FDR 목록 실패(ValueError) → 2026-12-24 목록 사용'], PR ['종목 목록: FDR 목록 실패(ValueError) → 2026-12-24 목록 사용']

| 파일 | main = 저장소 기록 | PR = main | PR = 저장소 기록 |
|---|---|---|---|
| A/trades.csv | 같음 | 같음 | 같음 |
| A/nav.csv | 같음 | 같음 | 같음 |
| C/trades.csv | 같음 | 같음 | 같음 |
| C/nav.csv | 같음 | 같음 | 같음 |
| c_orders_next.csv | 같음 | 같음 | 같음 |

## 직전 장부에서 그날을 정규 처리

- 상태: main processed, PR processed (시작 장부 2026-12-23)
- 바로 다시 돌리면: main already_done, PR already_done
- 대상 종목: main 2538, PR 2538 · PR의 universe.csv: {'rows': 2538, 'left': 0, 'gaps': 0}
- 경고: main ['종목 목록: FDR 목록 실패(ValueError) → 2026-12-24 목록 사용'], PR ['종목 목록: FDR 목록 실패(ValueError) → 2026-12-24 목록 사용']

| 파일 | main = 저장소 기록 | PR = main | PR = 저장소 기록 |
|---|---|---|---|
| A/trades.csv | 같음 | 같음 | 같음 |
| A/nav.csv | 같음 | 같음 | 같음 |
| C/trades.csv | 같음 | 같음 | 같음 |
| C/nav.csv | 같음 | 같음 | 같음 |
| c_orders_next.csv | 같음 | 같음 | 같음 |


- main 1f53c19, PR fix/ledger-missing-trades 16f0f4b
