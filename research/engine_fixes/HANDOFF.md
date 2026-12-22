# 작업 지시서: 추세추종 엔진 수정 PR 2건

- 작성: 총괄PM, 2026-12-22. 받는 쪽: 추세추종 담당 세션(소유자가 따로 연다).
- 소유자 결정(2026-12-22): 총괄PM은 엔진 코드를 바꾸지 않는다. 이 세션이 맡는다. **1번 묶음과 2번 묶음은 PR을 나눈다. 2번 묶음은 재현 회귀 시험과 독립 검토까지 포함해 12-29(화)까지 PR을 완성한다.**
- 저장소: `https://github.com/74cf4xxtd8-dev/trend-following` (공개). PC에 `gh`가 없어도 할 수 있게 적었다.

## 0. 한눈에

| | PR ① 엔진 오류 수정 | PR ② 장부 누락 방지 |
|---|---|---|
| 내용 | 거래정지일 가짜 손절, 이름 거름 오탐, 미완성 막대 20:05, 보유 종목 정지 경고 | 일봉 수집 실패·상장폐지 때 거래가 장부에서 사라지는 문제 |
| 준비된 것 | 수정안 patch 4개, 전후 비교, 독립 검토, 결정 문서 초안 | 재현 시험 7개(지금 엔진에서 5개 실패). **수정안은 없다** |
| 브랜치 | `fix/engine-halt-name-time` (main에서) | `fix/ledger-missing-trades` (**①의 브랜치에서**) |
| 목표일 | 12-26(토) (총괄PM 제안) | **12-29(화) (소유자 지정)** |
| 병합 | 소유자. 늦어도 12-30(수) 20:30 전 | 소유자. ①이 병합되고 첫 배치를 확인한 뒤. 늦어도 12-30(수) 20:30 전 |

12-30을 넘기면 둘 다 **01-12 이후**에 병합한다(12-31 이후와 PDS 잠금 주간 01-02~11에는 병합하지 않음).

## 1. 지킬 것

1. `ledger/`를 손으로 고치거나 커밋하지 않는다. PR에 `ledger/` 변경이 들어가면 안 된다.
2. **`python -m minervini.daily`를 기본값으로 실행하지 않는다.** 저장소의 `ledger/`를 덮어쓴다. 비교는 4절의 도구로 한다(임시 폴더에서 돈다).
3. `.github/workflows/daily.yml`, Secrets, 예약 시각을 바꾸지 않는다. `daily`를 수동 실행하지 않는다.
4. **브랜치 이름을 `test/`로 시작하지 않는다.** `daily.yml`이 `test/**` push에도 돌고, 같은 대기열이라 실제 배치를 밀 수 있다.
5. main에 직접 push하거나 병합하지 않는다. 병합은 소유자가 GitHub 화면에서 한다.
6. TRADE_MODE는 PAPER 그대로. 규칙 숫자(`config.py`의 손절·익절·비용 등)는 바꾸지 않는다.
7. **평일 19:50부터 그날 정기작업이 끝날 때까지는 새 작업을 시작하지 않는다**(소유자 결정 2026-12-22, 01-12부터 적용. 그 전에도 배치와 부딪히지 않게 권장. 장애 대응 제외).
8. `C:\Projects\MINERVINI`(보관 중인 옛 봇)는 쓰거나 지우지 않는다.

## 2. 준비 (PC, PowerShell)

필요한 것: Git, Python 3.12.

```powershell
cd C:\Projects
Test-Path .\trend-following        # True면 아래 clone을 건너뛰고 '이미 있을 때'로
git clone -c core.autocrlf=false https://github.com/74cf4xxtd8-dev/trend-following.git
cd trend-following
```

이미 있을 때: `git remote -v`가 위 주소인지, `git status`에 저장 안 한 변경이 없는지 먼저 본다. 변경이 있으면 지우지 말고 소유자에게 묻는다. 줄바꿈이 바뀐 채 받아진 폴더면 patch가 안 맞을 수 있다. 그때는 기존 폴더를 두고 `C:\Projects\trend-following-fix`에 위 clone을 새로 한다.

```powershell
git config core.autocrlf false
git fetch origin
git switch main
git pull --ff-only
```

공통 준비. 참고 자료와 비교 기준은 옆 폴더에 따로 펼친다(작업 폴더와 섞이지 않는다).

```powershell
git worktree add --detach ..\tf-research origin/research/engine-fixes
git worktree add --detach ..\tf-main origin/main
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:PYTHONUTF8 = "1"              # 새 창을 열 때마다. 없으면 한글 파일에서 오류가 날 수 있다
python -m pytest tests -q          # 27 passed 여야 한다
```

- `Activate.ps1`이 막히면 `.\.venv\Scripts\python.exe`를 직접 쓴다.
- patch 파일을 `git show … > 파일`로 저장하지 않는다. PowerShell이 글자 형식을 바꿔 적용이 안 된다. 위 `tf-research` 폴더의 파일을 쓴다.
- `.venv`는 `.gitignore`에 없다. `Add-Content .git\info\exclude '.venv/'`로 이 PC에서만 숨긴다. 커밋할 때 `git add -A`를 쓰지 말고 파일을 지정한다.

먼저 읽을 것
- `CLAUDE.md`(이 저장소의 규칙)
- `..\tf-research\research\engine_fixes\README.md`: 수정안, 비교 결과, 독립 검토, 남은 판단
- `..\tf-research\research\engine_fixes\results.md`: 전체 비교 표

## 3. PR ① 엔진 오류 수정

```powershell
git switch -c fix/engine-halt-name-time origin/main
$p = "..\tf-research\research\engine_fixes\patches"
git apply "$p\1-halt.patch" "$p\2-name.patch" "$p\3-time.patch" "$p\4-halt-warning.patch"
python -m pytest tests -q          # 42 passed
```

`git apply`가 실패하면 main이 그 사이 바뀐 것이다. 억지로 넣지 말고 바뀐 부분을 읽고 손으로 옮긴다.

할 일
- [ ] **정할 것 하나**: 120일 한도 날이 정지 중이면 재개 첫날 시가에 판다(수정안의 규칙). README '담당 에이전트가 판단할 것' 1번의 표를 보고 확정한다. 금융 판단이라 소유자에게 묻지 않고 근거를 결정 문서에 적는다(G-05).
- [ ] 결정 문서 `docs/decisions/2026-12-DD-engine-fixes.md`: README 내용을 옮기되 확정한 규칙으로 쓴다. 규칙 버전을 v1.2로 올릴지도 여기서 정한다.
- [ ] `pm/decisions.md`(다음 번호)와 `pm/status.yaml` 갱신
- [ ] 가능하면 정지가 섞인 `daily.run` 전체 흐름 시험 추가
- [ ] 수정안을 바꾸면 바뀐 부분을 새 맥락에서 다시 검토한다. 그대로 쓰면 아래 '검토 상태'로 충분하다.
- [ ] 다 되면 **② 브랜치를 만들기 전에 커밋한다**(7절). 새 파일 `tests/test_universe.py`를 빠뜨리지 않는다.
- [ ] 4절의 장부 비교. **결과가 "A·C trades.csv·nav.csv 같음"이어야 한다.** 다르면 PR에 어떤 거래가 왜 바뀌는지 적고 승인 요청에 넣는다.

검토 상태는 5-1절의 표를 그대로 PR 본문과 승인 요청에 옮긴다.

## 4. 장부 비교 (두 PR 모두, 병합 직전에 한 번 더)

지금 엔진과 고친 엔진으로 운영 배치를 임시 폴더에서 재현해 장부가 달라지는지 본다. 저장소의 `ledger/`는 읽기만 한다. 시세를 받는 첫 줄이 10분 넘게 걸린다.

```powershell
git fetch origin
git -C ..\tf-main checkout --detach origin/main      # 최신 장부로
$c = "..\tf-research\research\engine_fixes\compare.py"
Remove-Item -Recurse ..\tf-out -ErrorAction SilentlyContinue   # 이 비교가 만든 결과 폴더
python $c fetch-ops --engine ..\tf-main --ledger ..\tf-main\ledger --cache ..\tf-cache --out ..\tf-out
python $c ops --engine ..\tf-main --variant base --cache ..\tf-cache --out ..\tf-out
python $c ops --engine . --variant all --cache ..\tf-cache --out ..\tf-out
python $c report --cache ..\tf-cache --out ..\tf-out
```

읽는 법(`..\tf-out\results.md` 또는 화면 출력)
- `지금 엔진`의 `same_as_committed`가 모두 true여야 비교를 믿을 수 있다. false면 시세가 나중에 고쳐진 것일 수 있으니 원인부터 본다.
- `모두 적용`의 `same_as_base`에서 `trades.csv`·`nav.csv`가 true면 장부에 변화가 없다. `c_orders_next.csv`는 종목이 6개 늘어 RS 점수 소수점이 달라지므로 false가 정상이다.
- PR ②를 비교할 때는 `--engine .`이 ②의 브랜치여야 한다. ①이 이미 병합됐으면 `tf-main`도 ①을 포함하므로 모두 true가 기대값이다.

장 마감 뒤 20:05~20:41 사이에는 하지 않는다. 배치가 그날 장부를 커밋하면 다시 비교한다.

## 5. PR ② 장부 누락 방지

### 문제
배치는 매번 그날 받은 종목만으로 처음부터 다시 계산한다. 그래서 장부에 있던 종목의 일봉이 없으면 그 거래가 없던 일이 된다.

| 상황 | 지금 | 근거 |
|---|---|---|
| 보유 종목의 일봉 수집이 실패(전체의 2%까지 정상 처리) | 그날 장부에서 거래가 사라지고 경고 없음. 다음 날 받아지면 돌아옴 | `daily.py` `run()`의 `fail_ratio > 0.02` |
| 일봉이 빈 표로 옴 | 같음. 실패 수에도 안 들어감 | `collect.to_long`이 빈 표를 건너뜀 |
| 보유 종목이 상장폐지되거나 목록·이름 거름에서 빠짐 | 영구히 사라지고 경고 없음 | `codes`가 오늘 상장목록에서만 나옴 |
| 이미 청산된 종목이 목록에서 빠짐 | 과거 청산과 평가액이 바뀜. 경고는 "가격 데이터 수정으로 보임"으로 원인이 틀림 | `compare_previous` |

12-21까지 실제로 생긴 일은 없다. PR ①이 들어가면 정지된 종목이 가짜 청산 없이 보유로 남으므로 이 문제가 더 중요해진다.

### 재현 시험
```powershell
git switch -c fix/ledger-missing-trades fix/engine-halt-name-time
Copy-Item ..\tf-research\research\engine_fixes\test_ledger_missing.py tests\
python -m pytest tests\test_ledger_missing.py -q     # 고치기 전: 5 failed, 2 passed
```
이 결과(5개 실패)를 PR 본문에 적고, 고친 뒤 전체 49개가 통과하는 것을 보인다. 시험은 고치는 방법을 정하지 않는다. 임시 코드로 7개를 모두 통과할 수 있는 것은 확인했다. **7개 통과가 아래 조건을 모두 만족했다는 뜻은 아니다.** 조건 4(신규 진입 금지), 조건 6(보유 소실 감지와 문구), C 계좌, 일봉이 아예 없는 종목의 평가액은 시험이 없으니 직접 추가한다. **시험을 느슨하게 바꿔 통과시키지 않는다.** 시험이 틀렸다고 판단하면 이유를 PR에 적는다.

### 만족할 조건
1. 장부에 있는 종목(보유·청산 모두)이 오늘 상장목록에 없어도 일봉을 계속 받는다.
2. 상장 중인 장부 종목의 일봉이 실패하거나 비면 그날을 `data_incomplete`로 멈춘다. `last_date.txt`가 그대로라 다음 회차가 다시 처리한다. 메시지에 종목코드를 넣는다.
3. 목록에서도 빠지고 일봉도 더는 오지 않는 종목 때문에 배치가 **영원히 멈추면 안 된다.** 마지막 기록을 유지하고 경고한다.
4. 목록에서 빠진 종목으로 **새로 진입하지 않는다.** 이미 있는 거래만 이어서 계산한다.
5. 과거 청산과 과거 평가액이 바뀌지 않는다.
6. 보유 거래가 사라지는 것도 `compare_previous`가 찾아 경고하고, 문구가 원인을 맞게 말한다.
7. 장부와 상관없는 종목의 실패는 지금처럼 2%까지 허용한다. 장부가 없는 첫 실행도 된다.

### 정할 것 (담당 세션, 근거를 결정 문서에)
- 상장폐지된 보유 종목을 언제 얼마에 닫을지. 연구에서는 마지막 거래일 종가로 닫았다. 정리매매가 있으면 마지막 거래일 종가에 이미 반영되지만, 거래 재개 없이 폐지되면 실제 회수액과 크게 다를 수 있다. 가정을 적는다.
- 목록에서 빠진 종목을 RS·게이트 계산에 넣을지. 빼면 과거 RS·게이트가 바뀌어 다른 종목의 과거 거래까지 달라질 수 있다.
- 조건 3의 종목을 평가액·20자리 계산에서 어떻게 다룰지. 재현 시험은 거래 줄이 남는지만 본다.
- 2로 멈춘 날 알림. 텔레그램 경고는 마지막 예약 회차(23:11)에서만 간다. 수동 실행에서는 가지 않는다.

### 확인하지 못한 것
- 운영 경로(`collect.stock_daily`, FinanceDataReader)가 상장폐지 종목의 일봉을 주는지. 연구에서는 다른 주소(siseJson)로 받았다. **구현 전에 폐지 종목 몇 개로 확인한다**(예: 메리츠증권 008560, 연우 115960). 안 오면 조건 3이 상장폐지의 기본 경로가 된다.

### 독립 검토 (PR 완성 조건)
구현한 세션이 아닌 **새 맥락**에서 한다. 검토자에게 이 5절과 PR 차이만 주고 구현 과정은 주지 않는다. 볼 것: 재현 시험이 약해지지 않았는지, 정상인 날의 결과가 그대로인지(무작위 데이터로 수정 전후 비교), 배치가 영원히 멈추는 경우가 있는지, 날짜를 하루씩 늘려도 과거 기록이 그대로인지. 판정과 지적, 반영 여부를 PR 본문에 적는다. 검토 뒤 코드를 바꾸면 바뀐 부분을 다시 검토한다.

## 5-1. 재검토 상태 (소유자 지시 2026-12-22: 승인 요청에 반드시 구분해 적는다)

| 구분 | 내용 | 독립 검토 | 재검토 |
|---|---|---|---|
| 1판 수정안 | 거래정지일 처리, 이름 거름 1판, 20:05 기준 | 2026-12-22 '수정 후 통과' | 해당 없음 |
| **검토 후 수정분** | 이름 거름 정밀화, 보유 종목 정지 경고, 추가 시험 | - | **재검토함.** 2026-12-22 새 맥락 '통과'(낮은 지적 2건은 아래) |
| **장부 소실 묶음: 재현 시험** | `test_ledger_missing.py` 7개 | 2026-12-22 '수정 후 통과' | **재검토 안 함.** 지적대로 시험을 강화했고, 강화한 뒤에는 실행으로만 확인 |
| **장부 소실 묶음: 엔진 수정** | 아직 만들지 않음 | **없음** | 담당 세션이 구현한 뒤 새 맥락 검토 필수 |

검토 후 수정분의 낮은 지적(고칠지는 담당 세션이 판단, 고치면 다시 검토)
- `스팩(관리)`, `스팩제5호`처럼 지금 목록에 없는 표기는 거르지 못한다.
- 같은 종목을 두 번 보유하면 정지 경고에 이름이 두 번 나온다.

승인 요청에는 '검토 후 수정분'과 '장부 소실 묶음'을 **한 문장으로 합치지 말고 줄을 나눠** 적는다. 담당 세션이 코드를 더 바꾸면 그 부분을 '재검토 안 함'으로 되돌리고, 다시 검토한 뒤에만 '재검토함'으로 바꾼다.

## 6. 두 PR이 겹치는 곳

| 파일 | PR ① | PR ② |
|---|---|---|
| `minervini/daily.py` | 기준 시각 2곳, `account_view`의 `stale`, 경고 문구 | `run()`의 수집·검사, `compare_previous`, 경고 |
| `minervini/trades.py` | 정지일 처리 | 상장폐지 청산을 넣는다면 |
| `minervini/universe.py` | 이름 거름 | - |
| `minervini/collect.py` | - | 빈 표 처리를 넣는다면 |
| `tests/` | `test_engine.py`, `test_universe.py` | `test_ledger_missing.py`(새 파일) |
| `docs/`, `pm/` | 결정 문서, `decisions.md`, `status.yaml` | 결정 문서(다른 파일), `decisions.md`, `status.yaml` |

`daily.py`가 겹치므로 ②는 ①의 브랜치에서 시작한다. ①이 바뀌거나 병합되면 ②에서 `git fetch origin` 뒤 `git merge`로 합친다(rebase·force push 하지 않음). ①이 병합되기 전에는 ②의 PR 화면에 ①의 변경도 함께 보인다. PR 본문 첫 줄에 "①을 먼저 병합"이라고 적는다.

## 7. push와 PR 만들기 (gh 없이)

```powershell
git status                       # ledger/ 와 .venv 가 없는지 확인
git add <바꾼 파일들>
git commit
git push -u origin fix/engine-halt-name-time
```

push할 때 GitHub 로그인 창이 뜨면 소유자가 로그인한다. PR은 아래 주소를 브라우저로 열어 만든다. 제목과 본문은 세션이 써서 소유자에게 준다. 소유자가 **Create draft pull request**를 누른다.

- ① `https://github.com/74cf4xxtd8-dev/trend-following/compare/main...fix/engine-halt-name-time?expand=1`
- ② `https://github.com/74cf4xxtd8-dev/trend-following/compare/main...fix/ledger-missing-trades?expand=1`

PR 본문에 넣을 것: 무엇을 왜 바꿨는지 / 시험 결과 / 장부 비교 결과와 기준일 / 독립 검토 판정과 5-1절의 재검토 상태 표 / 되돌리는 방법 / 병합 가능 기간. PR을 만들면 GitHub이 `tests`를 돌린다. 초록불인지 확인한다. 이슈 #30에 답글로 PR 번호를 남긴다(브라우저에서 소유자가 붙여 넣기).

## 8. 소유자가 할 일

| 언제 | 무엇 |
|---|---|
| 준비할 때 | GitHub 로그인(뜨면) |
| ① 준비되면 | PR 만들기 → 내용 확인 → **병합 승인·클릭** |
| ① 병합한 날 밤 | 배치가 돌았는지, 텔레그램 요약에 이상한 경고가 없는지 |
| ② 준비되면(12-29) | PR 만들기 → 독립 검토 판정 확인 → **병합 승인·클릭** |

- 병합은 **평일 20:30~자정을 피한다.** GitHub 예약이 새벽까지 늦게 도는 날이 있으니 그날 `ledger:` 커밋이 올라온 뒤나 낮에 한다.
- 병합하면 다음 배치가 12-01부터 다시 계산한다. 4절 비교에서 변화가 없으면 장부 값은 그대로다.
- 되돌리기: GitHub의 Revert로 되돌리면 다음 배치가 옛 규칙으로 다시 계산한다.

## 9. 끝났다고 볼 조건

- [ ] PR ① 병합, 첫 배치 정상, 장부 변화 없음(또는 승인된 변화만)
- [ ] PR ② 12-29까지 완성: 재현 시험 포함 전체 통과, 새 맥락 독립 검토, 장부 비교
- [ ] 이슈 #30에 결과를 남기고 ①이 운영에서 확인되면 닫기
- [ ] `git worktree remove ..\tf-research`, `..\tf-main`. `..\tf-cache`와 `..\tf-out`은 이 작업이 만든 폴더라 지워도 된다

테스트 통과와 운영 확인을 구분해 보고한다. 확인 못 한 것은 그대로 적는다.

## 참고
- 이슈 [#30](https://github.com/74cf4xxtd8-dev/trend-following/issues/30), 연구 PR [#33](https://github.com/74cf4xxtd8-dev/trend-following/pull/33)(병합 안 함)
- 매일 깨우기 예약 작업은 12-22에 총괄PM이 새로 만들었다. 이 작업에서는 건드리지 않는다.
