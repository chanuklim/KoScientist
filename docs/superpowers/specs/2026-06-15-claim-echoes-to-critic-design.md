# claim_echoes 게이트 제거 → claim_critic 입력-echo 판정 설계

- **작성일**: 2026-06-15
- **대상**: `recipe_gate.py`(규칙 제거), `claim_critic.py`(parameters 인지 강화)
- **배경**: iter9 gate 감사 결과 `claim_echoes_parameter`(결정적 값-일치 규칙)가 12편을 차단했는데, 상당수가 false positive였다: (1) 같은 측정 결과가 parameters와 target_claims에 **중복 등재**(예 cond-mat_0510442의 임계지수), (2) 서로 다른 claim이 모두 **1.0 등 작은 값과 우연 충돌**(cond-mat_0408049), (3) **secondary claim 1개**가 논문 전체를 차단(0704.1952). 파이프라인 순서상 claim_critic(논문 인지 LLM)이 먼저 is_input을 drop한 뒤, 이 결정적 게이트가 critic이 "정당한 결과"로 통과시킨 claim을 단순 값-일치로 뒤집어 막는다.
- **목적**: 결정적 게이트를 제거하고 입력-echo 판정을 **논문 인지 claim_critic**에 일임해, false positive 과차단을 없애면서 진짜 입력-echo는 계속 잡는다. anti-gaming 불변식 유지.

## 구성요소

### 1. 게이트 규칙 제거 (`src/repro/recipe_gate.py`)
- `gate_recipe`에서 `claim_echoes_parameter` 블록 삭제.
- 전용 헬퍼 `_parameter_floats`, 상수 `_ECHO_REL_TOL` 삭제(다른 곳 미사용). `import math`는 nonfinite 검사에서 계속 사용하므로 유지.
- 남는 규칙: `no_target_claims`, `nonfinite_claim`, `all_low_confidence`, `suspicious_tolerance`, `under_specified` — 변경 없음.

### 2. claim_critic 강화 (`src/repro/claim_critic.py`)
- `verify_claims(paper, recipe, llm)`가 각 후보 claim에 대해 결정적 힌트 `restates_param`을 계산: claim 값(0 제외)과 `math.isclose`(rel_tol 1e-9)로 같은 float 값을 가진 `recipe.parameters` 항목의 이름(없으면 빈 문자열/None). 기존 echo 매칭 로직과 동일한 0-면제.
- 이 힌트를 per-claim JSON(현재 key/value/units/source_quote/quote_found)에 `restates_param` 키로 추가.
- VERIFY_SYSTEM/INSTRUCTIONS에 지시 추가: "각 claim의 restates_param이 비어있지 않으면 그 값이 입력 파라미터 값과 같다는 뜻이다. 재현이 *설정*하는 입력을 결과로 잘못 올린 것이면 keep=false, reason=is_input. 단 논문이 *계산*한 결과가 우연히 그 값과 같거나, 같은 결과가 파라미터에 중복 등재된 경우는 keep=true로 유지하라."
- 판정/적용은 기존 그대로(verdict별 keep, drop 사유 기록, 남은 claim 0개면 recipe.target_claims 비고 → gate의 no_target_claims가 처리).

### 3. reproduce 단계 echo critic
- 변경 없음. 코드 산출값이 소스 리터럴과 일치하는 하드코딩은 reproduce 단계 `critic.find_echoed_outputs` + `verify(echoed_keys=)`가 계속 차단 — 노골적 echo 안전망 유지.

## anti-gaming
- claim_critic은 추출 단계(블라인딩 이전) 실행, param/claim 값 노출은 무관(이미 claim 값을 봄). reproduce 단계 echo critic·blind repair·tolerance 불변 모두 유지.

## 비용·하위호환
- 추가 LLM 호출 0(verify_claims 프롬프트 확장 + 결정적 힌트 계산).
- 기존 claim_echoes_parameter 게이트 테스트는 제거. claim_critic에 restates_param 기반 테스트 추가.
- 검증 재실행: 추출기 프롬프트는 그대로지만 **verify_claims 프롬프트가 바뀌어 verify cassette miss** → recipe 단계 verify + gate + reproduce 신규(ingest·extract cassette 히트).

## 테스트 (FakeClient, 네트워크 없음)
- `recipe_gate`: `claim_echoes_parameter` 규칙·관련 테스트 제거; 나머지 규칙 테스트 유지(green).
- `claim_critic`:
  - restates_param이 prompt blob에 포함됨(파라미터 값과 같은 claim에 대해 파라미터 이름이 실림).
  - LLM이 is_input으로 drop한, param-일치 claim은 제외; keep한 claim은 유지(중복/우연 케이스 시뮬레이션).
  - param과 값이 다른 claim은 restates_param이 빈 값.

## 검증 (실행)
dev 재실행 → gate `claim_echoes_parameter` 0 확인, reached_reproduce·claim 통과 변화 측정. **정직성 지표**: 살아난 claim이 실제 재현(acceptable)으로 이어지는가, 아니면 reproduce 단계 numeric_mismatch로 이동만 하는가. report_iter9 대비 비교, usage 비용 집계.

## 비목표
- claim_critic의 value_mismatch/key_mismatch 로직 변경(그대로).
- reproduce 단계 echo critic 변경(그대로).
- 작은-값 우연충돌의 추가 휴리스틱(LLM 판정으로 충분).
