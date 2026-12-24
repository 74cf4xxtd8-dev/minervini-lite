# PR 전후 비교 (기준일 2026-12-23, 자동 생성)

## 최신 장부 위에서 같은 날 다시 계산

- 상태: main processed, PR processed (시작 장부 2026-12-23)
- 바로 다시 돌리면: main already_done, PR already_done
- 대상 종목: main 2538, PR 2538 · PR의 universe.csv: {'rows': 2538, 'left': 0, 'gaps': 0}
- 경고: main [], PR []

| 파일 | main = 저장소 기록 | PR = main | PR = 저장소 기록 |
|---|---|---|---|
| A/trades.csv | 같음 | 같음 | 같음 |
| A/nav.csv | 같음 | 같음 | 같음 |
| C/trades.csv | 같음 | 같음 | 같음 |
| C/nav.csv | 같음 | 같음 | 같음 |
| c_orders_next.csv | **다름** | 같음 | **다름** |

## 직전 장부에서 그날을 정규 처리

- 상태: main processed, PR processed (시작 장부 2026-12-22)
- 바로 다시 돌리면: main already_done, PR already_done
- 대상 종목: main 2538, PR 2538 · PR의 universe.csv: {'rows': 2538, 'left': 0, 'gaps': 0}
- 경고: main [], PR []

| 파일 | main = 저장소 기록 | PR = main | PR = 저장소 기록 |
|---|---|---|---|
| A/trades.csv | 같음 | 같음 | 같음 |
| A/nav.csv | 같음 | 같음 | 같음 |
| C/trades.csv | 같음 | 같음 | 같음 |
| C/nav.csv | 같음 | 같음 | 같음 |
| c_orders_next.csv | **다름** | 같음 | **다름** |


- main ec7f6b3, PR fix/ledger-missing-trades 16f0f4b
