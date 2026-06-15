# 구현 전 plan 단계 (PaperCoder식) — numeric_mismatch 공략 설계

- **작성일**: 2026-06-15
- **대상**: 신규 `src/repro/planner.py`, `src/repro/implementer.py`(plan 주입), `src/repro/orchestrator.py`(plan 1회 생성)
- **배경**: dev 최대 실패는 numeric_mismatch(코드는 실행되나 틀린 숫자) — 모델의 수학→코드 변환에서 방법이 미묘하게 어긋남. 선행연구 PaperCoder(ICLR 2026, `reference/paper_reproduction/`)는 plan→analyze→generate 단계로 구현 정확도를 높였다. 우리 파이프라인엔 명시적 plan 단계가 없다.
- **목적**: implement 전에 **명시적 구현 계획**(방법→알고리즘 매핑·수치 선택·함정)을 세워 implementer를 가이드, numeric_mismatch를 줄인다. anti-gaming 불변식(블라인딩·echo critic·tolerance 불변)은 유지.

## 구성요소

### 1. planner (신규 `src/repro/planner.py`)
- `ImplementationPlan(BaseModel)`: `approach: str`(지배모델→수치기법 매핑), `steps: list[str]`(순서 구현 단계), `pitfalls: list[str]`(흔한 실수: 경계조건·수렴 tolerance·평균/realization 횟수·단위·이산화 등).
- `make_plan(recipe: ReproductionRecipe, llm: LLMClient) -> ImplementationPlan`:
  - implementer가 보는 것과 **동일한 블라인드 recipe**에서 계획 생성 → 계획에 target 값이 들어갈 수 없음. `implementer._blinded_recipe_json`을 재사용(import).
  - `complete_model`로 스키마 강제. 시스템 프롬프트: "재현 코드를 작성하기 전의 구현 계획을 세워라. 방법·수치기법·단계·함정만. 결과 수치는 모름(블라인드)."

### 2. implementer 통합 (`implementer.py`)
- `implement_recipe(recipe, llm, *, feedback=None, plan=None)`:
  - `plan`이 주어지면 프롬프트에 `"IMPLEMENTATION PLAN:\n" + 직렬화(plan)`를 블라인드 recipe와 함께 주입.
  - 값 비노출 유지(plan은 블라인드 recipe 산물이라 값 없음).
- `plan=None` 기본 → 기존 동작·테스트 무영향.

### 3. orchestrator 통합 (`orchestrator.py`)
- `reproduce()`가 **수리 루프 이전에 `make_plan`을 1회 호출**, 그 plan을 모든 attempt의 `implement_recipe(..., plan=plan)`에 재사용.
- plan 생성 실패(ValidationError)는 치명적이지 않게 처리: plan=None으로 폴백해 기존 경로로 진행(견고성).
- 반복 개선은 기존 repair feedback이 담당(plan은 안정적이라 재생성하지 않음).

### 4. 범위
- reproduce 경로(= bench)에만 적용. standalone `repro implement` CLI는 변경하지 않음.

## anti-gaming
- plan은 블라인드 recipe(값·tolerance 제거)에서 생성 → 정답값 비포함. implementer 블라인딩 유지. echo critic·blind repair feedback·tolerance 불변 모두 그대로.

## 비용·하위호환
- 논문당 +1 LLM콜(plan, 1회). cassette 경유라 재실행 저렴.
- bench 재실행 시 recipe 단계 무변경 → ingest·recipe cassette 재사용, plan+reproduce만 신규 호출.
- `plan=None` 기본으로 기존 implementer/orchestrator 테스트 유지.

## 테스트 (FakeClient, 네트워크 없음)
- planner: ImplementationPlan 파싱; make_plan이 **블라인드 recipe**를 사용함을 확인(예: recipe에 target value=0.7317을 넣고, planner에 전달된 프롬프트 텍스트에 "0.7317"이 없음).
- implementer: `plan` 주입 시 프롬프트에 plan 내용 포함; target 값 비노출 유지(기존 블라인딩 테스트 유지).
- orchestrator: make_plan이 정확히 1회 호출되고 결과가 attempt들의 implement에 전달됨(FakeClient 호출 순서/카운트로 검증); plan 실패 시 None 폴백.

## 검증 (실행)
plan 적용 후 dev 70편 재실행 → numeric_mismatch(시도)·reached 평균 score를 plan 없는 iter7 대비 비교. usage 로깅으로 비용 집계.

## 비목표
- AIDE식 multi-candidate(별도 사이클).
- standalone `implement` CLI에 plan 추가.
- 반복마다 plan 재생성(repair feedback이 반복을 담당).
