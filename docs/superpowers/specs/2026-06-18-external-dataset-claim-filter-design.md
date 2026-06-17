# 외부 데이터셋 의존 claim 필터 + drop 사유 리포트 집계 — 설계

- **작성일**: 2026-06-18
- **대상**: `src/repro/claim_critic.py`(VERIFY 기준 추가), `src/repro/bench.py`(리포트 집계), 테스트
- **근거**: 2026-06-18 numeric_mismatch 전수 분류(`docs/superpowers/experiments/2026-06-18-numeric-mismatch-classification-and-reproduction.md`)에서 최신 dev 실험의 #1 실패(numeric_mismatch 34편)를 분석한 결과, **~35%(12편)가 특정 실측 데이터셋(실제 인터넷/WWW 그래프, 모바일 CDR, SocioPatterns RFID 접촉, FERC/Platts 전력망, WRDS+FDIC 은행 데이터, fMRI, Virus Bulletin 등)에 묶여 있어** 표준 제약(외부 데이터/코드 금지) 하에서는 **어떤 에이전트도 재현 불가능**하다. 이 claim들은 현재 7-iter reproduce 예산을 소진하고 compute 실패로 오분류된다.
- **목적**: 원리상 재현 불가능한 외부-데이터-의존 claim을 reproduce 경로에서 제외하고, 그 규모를 벤치 리포트에 정량화한다. **천장(acceptable rate)을 올리는 변경이 아니라 지표 위생(metric hygiene)** — 데이터 실패를 compute 실패로 오분류하는 것을 멈추고, 예산을 절약한다.

## 핵심 원칙 — 보수적, 기존 패턴 재사용

- 이 필터는 기존 `descriptive_fact` / `restates_param` 필터와 **동일한 성격**(원리상 재현 불가능한 항목 제거)이며, 같은 LLM VERIFY 패스에 기준 하나를 추가하는 방식이다. 스키마 변경·새 패스 없음.
- **과탈락(over-drop) 방지가 최우선**(iter6의 68% 과탈락 교훈). 합성망/closed-form으로 대체 가능한 claim은 논문이 실데이터로 *검증*했더라도 keep. 불확실하면 keep — 기존 "missing verdict → keep, benefit-of-the-doubt" 원칙 유지.
- **anti-gaming 불변식 무손상**: tolerance 미변경, blinding 미변경, echo critic 미변경. 잘못된 값을 통과시키지 않는다.

## 구성요소

### 1. claim_critic VERIFY 기준 (e) 추가 (`src/repro/claim_critic.py`)
- `VERIFY_SYSTEM`에 기준 (e) 추가: claim의 값을 reproduce하려면 **합성망/closed-form/제1원리로 대체 불가능한 특정 명명 실측 데이터셋**(실제 경험적 네트워크 토폴로지, 측정된 트레이스·로그, 설문·등록부·임상·금융 데이터)이 **반드시 필요**할 때만 `keep=false, reason=requires_external_dataset`.
- **보수 가드(프롬프트에 명시)**: 합성 모델로 생성 가능하거나 닫힌형으로 도출 가능한 quantity는, 논문이 같은 결과를 실데이터로도 보였더라도 keep. 판단이 애매하면 keep.
- 새 사유 문자열 `requires_external_dataset`는 기존 `_Verdict.reason` → `ClaimReview.dropped` → `claims_review.json` + `repro verify-claims` CLI 출력 경로를 그대로 탄다. 코드 구조 변경 없음(프롬프트 문자열 + 사유 토큰만 추가).

### 2. 벤치 리포트 drop-사유 집계 (`src/repro/bench.py`)
- `BenchReport`에 `claim_drop_reasons: dict[str, int]` 필드 추가.
- `aggregate(bench_dir)`가 paper별 `claims_review.json`을 읽어 `dropped[].reason`을 전 사유에 걸쳐 합산(`requires_external_dataset`, `descriptive_fact`, `is_input`, `value_mismatch`, `key_mismatch`, `no_source_quote`). 파일 부재·파싱 실패는 무시(기존 gate.json 처리와 동일하게 방어적).
- text/md 렌더(`gate_reasons` 줄 인근)와 json `model_dump` 양쪽에 노출. 정렬은 기존 `gate_reasons`와 동일하게 `sorted`.

### 3. 테스트 (TDD; 네트워크·실LLM 없이 FakeClient)
- `test_external_dataset_claim_dropped`: 실데이터 근거 claim에 대해 LLM이 `keep=false, reason=requires_external_dataset` → `review.dropped`에 해당 사유로 기록.
- `test_synthetic_model_claim_kept_despite_real_validation`(가드): 합성망/이론 claim은 keep=true로 유지(과탈락 방지의 회귀 핀).
- `test_external_dataset_criterion_in_prompt`: `requires_external_dataset`가 `VERIFY_SYSTEM`에 존재(`test_restates_param_hint_in_prompt` 패턴).
- `test_bench_report.py`: `claims_review.json`을 둔 가짜 bench 디렉터리에서 `claim_drop_reasons` 집계가 정확.

## 성공 지표
- **1차(기능)**: 위 4개 테스트 통과 + 전체 스위트 그린. 새 사유가 paper 아티팩트와 리포트 양쪽에 정확히 노출.
- **2차(운영, 선택)**: dev-70 재실행 시 `claim_drop_reasons.requires_external_dataset`가 분석에서 예측한 데이터-의존 편수(~10–12편 분량의 claim) 규모로 잡히고, reproduce에 도달하는 numeric_mismatch가 감소. acceptable rate는 거의 불변(천장 미변경)이거나, 완전-데이터-의존 논문이 `no_target_claims`로 빠지며 **reached 분모가 정직해져** reached-only 지표가 소폭 개선될 수 있음. 이 운영 재실행은 본 변경의 합격 조건이 아니라 후속 측정.

## 범위·비목표
- **범위**: 프롬프트 기준 1개 + 사유 토큰 1개 + 리포트 집계 필드 1개 + 테스트 4개. 코드 경로 구조 변경 없음.
- **비목표**: acceptable rate(천장)를 올리는 것 — 이 변경은 명시적으로 비-천장(metric hygiene). tolerance 조정, blinding/echo critic 변경, 새 게이트 규칙, 결정론적(비-LLM) 데이터셋 탐지(과탈락 위험 — LLM paper-aware 판정 유지). 운영 dev 재실행도 본 PR 비목표(후속).

## 리스크
- **과탈락**: 합성망 claim을 데이터-의존으로 오판해 정당한 재현 가능 claim을 떨어뜨릴 위험. 완화: 보수 가드 프롬프트 + 합성망-keep 회귀 테스트 + 불확실 시 keep 기본값.
- **이중 분류 모호**: `descriptive_fact`(인용된 사실, 계산 아님)와 `requires_external_dataset`(실데이터 위의 진짜 계산이나 데이터 부재로 불가) 경계. 프롬프트에서 둘을 구분: 전자는 "계산이 아님", 후자는 "계산이나 특정 실데이터 필요". 둘 다 drop이므로 오분류해도 동작 결과는 동일(사유 라벨만 차이) — 무해.
