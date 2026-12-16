# 코인 학습기 1차 구현 계획 (2026-12-10)

스펙: `docs/plans/learning-autosim-phase1-spec-2026-12-10.md` (이하 "스펙"). 이 문서는 순서와 파일, 확인 방법만 정한다. 규칙과 식은 스펙이 기준이다.

## 진행 방식

- 브랜치 `feat/learning-autosim`에서 작업한다(worktree 없음). master push는 사용자 승인 뒤에만 한다(push = OCI 자동 배포).
- 작업 하나 = 커밋 하나. 메시지는 `type: 한국어 설명`.
- 작업마다 테스트를 먼저 쓰고 통과시킨다. 작업 중에는 해당 테스트 파일만 돌리고, 확인 지점(★)에서만 전체 검증을 돌린다.
- 구현은 싼 모델 서브에이전트에 작업 단위로 맡기고, 본 세션은 확인 지점에서 검토한다.
- 새 패키지는 설치하지 않는다(백엔드는 기존 httpx·표준 라이브러리, 프런트는 기존 의존성).

전체 검증 명령(★에서 실행):

```
ADMIN_KEY="" PIN_CODE=1234 APP_SECRET=ci-test-secret python -m pytest crypto-volatility-bot/tests/ dashboard/tests/ --tb=short -q
ruff check crypto-volatility-bot/app dashboard/backend --select E,F,W --ignore E501
cd dashboard/frontend && npm run build && npm test
```

## 코드 배치

`dashboard/backend/services/autosim/` (새 패키지)

| 파일 | 내용 | 순수 함수 |
|---|---|---|
| `constants.py` | `RULESET_VERSION = "1.0"`, 부록 A의 모든 상수, 가중치, 53/47, 수수료 0.0005 | 예 |
| `bars.py` | 12h·3d 묶기, 진행 중 HTF 봉, 선물 1h → LTF 묶기 | 예 |
| `perspectives.py` | `score_htf_ltf`, `score_ict`, `score_onchain`, `score_vpa`, `score_wyckoff`, `score_safety` | 예 |
| `levels.py` | 부록 A-8 가격 후보 | 예 |
| `combine.py` | 가중평균, Safety 보정, 판정 | 예 |
| `planner.py` | 매매 계획과 건너뜀 사유 | 예 |
| `sizing.py` | 진입 금액 두 방식, 수수료·펀딩·R 계산 | 예 |
| `tracker.py` | 1시간봉 한 개를 받아 포지션 상태를 다음 상태로 | 예 |
| `analyze.py` | 위를 엮어 "t 시점 분석 한 건"을 내는 함수. 자동 실행과 과거 검증이 함께 쓴다 | 예 |
| `store.py` | `autosim_*` 테이블 읽기·쓰기 | 아니오 |
| `engine.py` | `run_autosim()` | 아니오 |
| `backtest.py` | 과거 검증 작업과 진행 상태 | 아니오 |
| `stats.py` | 통계 표 계산(거래 목록 → 표) | 예 |

그 밖: `collectors/binance_futures.py`(새 파일), `services/learning_indicators.py`(ATR·스윙 추가), `db/schema.sql`, `jobs/learning_collect.py`, `services/learning_settings.py`, `api/learning_routes.py`, 프런트 `components/learning/Simulator*.tsx`.

## 스펙에서 구체화한 결정

1. **봉 입력 규약**: 관점 함수는 "시간순 봉 목록, 마지막 봉이 현재 봉"을 받는다. 스윙 확정에는 마지막 봉을 쓰지 않는다(기준 스크립트가 진행 중 봉을 스윙 확정에서 뺀 것과 같게). 자동 실행에서는 마지막 봉이 막 마감된 신호 봉이고, 맞춤 표본 테스트에서는 진행 중 봉이다. 같은 함수가 둘 다 처리한다.
2. **봉 정렬**: 12h는 `open_time % 43_200_000 == 0`, 3d는 `open_time % 259_200_000 == 86_400_000`(바이낸스 BTCUSDT 3d 봉으로 확인). 1w는 저장된 주봉.
3. **선물 통계 테이블 분리**: 캔들은 봉 시작 시각, 통계(미결제약정·유통량·롱숏 비율)는 게시 시각이 기준이라 한 행에 넣으면 시각이 섞인다. `autosim_futures_1h(symbol, open_time, volume, taker_buy_volume)`와 `autosim_futures_stats(symbol, ts, open_interest, circ_supply, top_long_short_ratio)`로 나누고, 통계는 "`ts ≤ t`인 마지막 행"을 쓴다(맞춤에서 소수 7자리까지 일치한 사용법). 스펙 3절·12절에 반영함.
4. **진행 중 HTF 봉**: 1h·4h 분석의 12h·3d 봉은 1h·1d 마감 봉으로 만든다. 3d·1w의 진행 중 봉은 "마감된 일봉 + 그날 0시부터 t까지의 1시간봉"으로 만든다.
5. **분석 대상 봉 수가 모자랄 때**: LTF 60봉 미만이면 분석하지 않고 `skip_reason = insufficient_bars`(스펙 6절의 건너뜀 사유에 추가).

## 작업 순서

### 1단계. 순수 함수 (스펙 16절 1번)

| # | 작업 | 파일 | 테스트 | 완료 기준 |
|---|---|---|---|---|
| 0 | 브랜치 생성, 기준선 확인, 스펙·계획 문서 커밋 | docs | 전체 검증 | 현재 통과 수 기록 |
| 1 | ATR, 좌우 k봉 스윙 추가 | `learning_indicators.py` | `test_learning_indicators.py`에 추가 | 스윙이 오른쪽 k봉 전에는 확정되지 않음 |
| 2 | 봉 묶기와 진행 중 봉 | `autosim/bars.py` | `test_autosim_bars.py` | 12h·3d 정렬, 묶은 봉의 시가·고가·저가·종가·거래량, t 이후 봉이 들어오면 assert |
| 3 | 상수와 관점 함수 여섯 개 | `constants.py`, `perspectives.py` | `test_autosim_perspectives.py` | AC-2(항·조건별 켜짐/꺼짐), AC-3(뒤에 봉을 붙여도 t의 결과 동일) |
| 4 | 맞춤 표본 고정 자료와 대조 | `dashboard/tests/fixtures/autosim_calib/` | `test_autosim_calibration.py` | AC-2b(관점마다 10건 이상, 1점 이내) |
| 5 | 합산·판정 | `combine.py` | `test_autosim_combine.py` | AC-4 |
| 6 | 가격 후보와 계획 | `levels.py`, `planner.py` | `test_autosim_planner.py` | AC-5 |
| 7 | 진입 금액·손익 | `sizing.py` | `test_autosim_sizing.py` | AC-7 |
| 8 | 추적 상태 기계 | `tracker.py` | `test_autosim_tracker.py` | AC-6 |
| 9 | 분석 한 건으로 엮기 | `analyze.py` | `test_autosim_analyze.py` | 봉 목록 → 점수·판정·계획이 한 번에 나오고 결정적임 |

작업 4의 고정 자료는 `D:\Dev\coolify-migration\data\tyd-analysis\calib-scripts\`에 `build_fixture.py`를 새로 두어 만든다(표본별로 기준 스크립트가 실제로 쓴 봉·선물 자료를 필요한 길이만 잘라 저장, 기준 점수 포함). 사이트의 글과 표본 id 외 식별 정보는 넣지 않는다. 자료 크기는 합쳐서 2MB 이하로 한다.

★ 확인 지점 A: 전체 검증 통과, 본 세션이 `perspectives.py`·`tracker.py`를 스펙과 대조 검토.

### 2단계. 데이터 (스펙 16절 2번)

| # | 작업 | 파일 | 테스트 | 완료 기준 |
|---|---|---|---|---|
| 10 | 테이블 추가 | `db/schema.sql`, `autosim/store.py` | `test_autosim_store.py`, `test_legacy_sim_removal.py` 통과 | 6개 테이블 생성, 같은 행 두 번 쓰기에 안전 |
| 11 | 선물 수집기 | `collectors/binance_futures.py` | `test_autosim_collect.py` | AC-1. 선물 없는 종목은 빈 결과와 사유 |
| 12 | 수집 잡 연결과 백필 | `jobs/learning_collect.py` | 같은 파일 | 소스명 `binance-futures-1h`, `binance-futures-stats`, `binance-funding`. 대상 종목이 되면 캔들·펀딩은 전체, 통계는 30일 백필 |
| 13 | 설정 키 `autosim` | `services/learning_settings.py` | `test_learning_settings.py`에 추가 | 스펙 8절 표의 기본값·범위 검증 |

수집기 주의: 요청 한도(선물 분당 2,400, 통계 5분 1,000회), 429·418이면 그 실행을 멈추고 실패로 기록한다. 재시도 루프나 sleep으로 맞추지 않는다. 백필은 여러 실행에 나눠 이어 받는다(마지막 저장 시각부터).

### 3단계. 엔진과 과거 검증 (스펙 16절 3번)

| # | 작업 | 파일 | 테스트 | 완료 기준 |
|---|---|---|---|---|
| 14 | 실행 엔진 | `autosim/engine.py` | `test_autosim_engine.py` | AC-8의 (a)(b)(c), `enabled=false`면 수집만 |
| 15 | 통계 | `autosim/stats.py` | `test_autosim_stats.py` | 스펙 11절의 묶음·값, 30건 미만 표시 |
| 16 | 과거 검증 | `autosim/backtest.py` | `test_autosim_backtest.py` | AC-8의 (d), AC-9, 기준선 포함 |

엔진과 과거 검증은 둘 다 `analyze.py`와 `tracker.py`만 부른다. 판정 로직을 따로 두지 않는다.

★ 확인 지점 B: 전체 검증 통과.

### 4단계. 실제 데이터 검증과 사용자 확인 (스펙 16절 4번)

| # | 작업 | 산출물 |
|---|---|---|
| 17 | 로컬에서 추적 종목의 선물·펀딩 백필 후 과거 검증 실행(1h 2년, 4h 4년, 1d 전체) | `docs/plans/learning-autosim-backtest-<날짜>.md` (AC-12) |

★ **확인 지점 C (멈춤)**: 보고서를 사용자에게 보고한다. 성과가 없게 나올 수 있다. 여기서 5단계로 갈지, 규칙을 먼저 손볼지 사용자가 정한다. 답을 받기 전에는 5단계를 시작하지 않는다.

### 5단계. 연결과 화면 (스펙 16절 5번)

| # | 작업 | 파일 | 테스트 | 완료 기준 |
|---|---|---|---|---|
| 18 | 수집 잡 끝에서 `run_autosim()` 호출 | `jobs/learning_collect.py` | `test_autosim_engine.py`에 추가 | 세 잡 모두, 엔진 예외가 수집 결과 기록을 막지 않음(예외는 실행 이력에 실패로 기록) |
| 19 | API | `api/learning_routes.py` | `test_autosim_api.py` | AC-10 |
| 20 | 프런트 API·타입 | `lib/api.ts`, `components/learning/learningShared.ts` | `npm test` | 타입 오류 없음 |
| 21 | 시뮬레이터 탭(상태, 포지션 표·상세, 최근 분석) | `Learning.tsx`, `Simulator.tsx` | 화면 확인 | AC-11 앞부분 |
| 22 | 통계, 과거 검증, 설정 | `SimulatorStats.tsx`, `SimulatorBacktest.tsx` | 화면 확인 | AC-11 나머지 |
| 23 | 문서 갱신 | `README` 또는 `docs/`의 학습 탭 설명 | | 새 테이블·잡·API가 문서에 있음 |

화면 확인은 로컬 테스트 서버(테스트 값)를 ego-lite로 연다.

★ 확인 지점 D: 전체 검증 통과(AC-13). 사용자에게 결과를 보고하고 master push 승인을 받는다. 배포 뒤에도 시뮬레이터는 꺼진 상태이고, 사용자가 화면에서 켠다.

## 위험과 대비

| 위험 | 대비 |
|---|---|
| 배포 중 컨테이너가 겹쳐 잡이 두 번 실행 | 분석 유일 키와 포지션 `last_bar_time`(작업 10, 14). 테스트 AC-8 (c) |
| 과거 검증이 DB 락을 오래 잡음 | 시작 때 봉을 메모리로 읽고 결과만 끝에 씀(작업 16) |
| 1시간봉 2년 × 관점 6개 계산이 느림 | 먼저 그대로 재서 보고한다. 5분을 넘으면 스윙·EMA를 한 번만 계산해 넘기는 식으로 줄인다(결과가 같음을 AC-8 (d)로 확인) |
| 맞춤 규칙의 정의가 스펙 문장과 어긋남 | AC-2b가 기준 스크립트 점수와 대조한다 |
| 선물 수수료 0.05% 미확인 | 작업 7 전에 바이낸스 공식 수수료 페이지에서 확인하고 스펙 3-1절을 고친다 |
| 미결제약정·롱숏 비율이 30일만 조회됨 | 작업 12가 배포되는 날부터 쌓인다. 그 전 구간은 `missing`으로 통계에서 나뉜다 |

## 하지 않는 것

스펙 2절의 "1차에 넣지 않는 것" 전부. 특히 요청 분석과 Claude API(2차), 가중치 추천(3차), 기존 `learning_structure.py`·수동 모의매매·기존 화면 변경, 새 스케줄 잡, 새 패키지.
