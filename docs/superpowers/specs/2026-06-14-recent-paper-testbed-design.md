# 최신 논문 테스트베드 — 암기 편향 측정 설계

- **작성일**: 2026-06-14
- **대상**: `scripts/build_seed_testbed.py`(수집기 확장), 신규 `seed_recent/`, bench 실행(코드 변경 0)
- **근거**: ResearchCodeBench(NeurIPS 2025, `reference/paper_reproduction/`)는 *novel/최신* 논문으로 평가해 암기(memorization)를 배제. 우리 seed는 인용 수천의 고전 네트워크과학 논문이라 모델이 결과값을 외워 hardcode/echo가 끼고(iter7 suspected_hardcode 14), "정직한" 성공률이 왜곡된다.
- **목적**: 같은 도메인의 **2024–2025 최신 논문 ~100편**으로 별도 평가셋을 만들어, 고전(`bench_dev`) vs 최신(`bench_recent`)의 차이를 측정해 **암기 편향을 정량화**한다. 이 결과가 다음 단계(numeric_mismatch 공략)의 필요성·우선순위를 결정한다.

## 핵심 원칙 — 변수 격리
같은 도메인(네트워크과학/percolation), **연도만 2024–2025**로 다르게. 도메인을 바꾸면 난이도 교란이 생기므로 메모리 변수만 분리. 기존 OpenAlex 쿼리를 재사용하고 발행연도 필터만 추가.

## 구성요소

### 1. 수집기 확장 (`scripts/build_seed_testbed.py`)
- `collect`에 `--min-year`/`--max-year` 옵션 추가(기본은 기존 동작 유지). OpenAlex `publication_year` 필터로 2024–2025만.
- `--out-dir`(기본 `seed/`)와 `--manifest`(기본 `seed/manifest.json`) 옵션 추가 → `seed_recent/manifest.json`로 분리 출력.
- 기존 seed 논문(cond-mat/0007300) 및 기존 manifest의 arxiv_id는 중복 제외.
- 목표 ~100편(최신·동일 도메인). 최신 논문은 인용이 적으므로 citation 랭킹 대신 relevance+recency로 선별(최소 인용 임계 없음).
- `download`는 기존대로 `--out-dir`/`--manifest`만 가리키면 재사용.

### 2. 평가셋 split (`seed_recent/split.json`)
- 이 코퍼스는 통째로 held-out 비교셋 → dev/test 분할 불필요. **전원 dev, test=[]**로 직접 생성.
- `SplitFile` 스키마는 빈 test를 허용(검증은 비중복·무중복만). `make_split`은 비어있지 않은 test를 요구하므로 사용하지 않고, 전용 생성(스크립트 또는 직접 작성)으로 dev=all·test=[]·manifest_sha 기록.

### 3. 벤치 실행 (코드 변경 0)
기존 CLI 재사용:
```
repro bench run --split dev --seed-dir seed_recent \
  --manifest seed_recent/manifest.json --split-file seed_recent/split.json \
  --bench-dir runs/bench_recent
```
ingest→recipe(+claim 검증)→gate→reproduce 동일 파이프라인. cassette는 `runs/bench_recent/cassettes`.

### 4. 비교 분석
`runs/bench_recent` vs `runs/bench_dev`(report_iter7) 리포트 비교.

## 성공 지표 (암기 편향 확인 기준)
- **1순위: suspected_hardcode / echo 적발률**이 최신셋에서 유의하게 낮으면 = 고전셋 결과에 암기가 끼어 있었다는 직접 증거.
- 보조: 평균 score·acceptable·numeric_mismatch 비교.
- **교란 주의**: 최신 논문은 방법이 더 새로워 어려울 수 있음 → 점수 차만으로 결론짓지 않고 hardcode율 변화를 1차 신호로 삼는다. 리포트에 명시.

## 범위·비용
- 코드 변경 최소: 수집기 연도/출력 옵션 + 트리비얼 split 생성. 벤치는 기존 경로 재사용.
- 벤치 실행 ~100편 라이브(usage 로깅으로 비용 집계). ingest 포함이라 페이지 이미지 토큰이 큼(이전 전체 재실행 ~$1 규모 참고).

## 테스트
- 수집기: 연도 필터 경계(2023 제외, 2024–2025 포함), 출력 dir/manifest 분리, 기존 arxiv_id 중복 제외 — OpenAlex 호출은 모킹 또는 순수 필터 함수 단위 테스트.
- split: dev=all·test=[] 생성·로딩(빈 test 허용) 확인.
- 벤치/리포트: 기존 경로 재사용이라 신규 테스트 최소.

## 비목표
- numeric_mismatch 공략(PaperCoder plan / AIDE 다중후보) — 이번 결과를 보고 별도 사이클로 결정.
- 도메인 확장(네트워크과학 밖) — 변수 격리를 위해 같은 도메인 유지.
- 최신 코퍼스의 dev/test 분할 — held-out 비교셋이므로 불필요.
