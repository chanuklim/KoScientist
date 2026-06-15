# 미명시 파라미터 역할 재분류 (free vs required-missing) 설계

- **작성일**: 2026-06-15
- **대상**: `schemas.Parameter`(free 필드), `recipe_extractor`(프롬프트), `recipe_gate`(under_specified 카운트), `implementer`(free 안내)
- **배경**: dev 실패의 ~60%가 recipe 단계(gate 차단)이고, `under_specified`(미명시 파라미터 다수)가 그 한 축(10편). 데이터 검사 결과 미명시로 잡힌 파라미터는 대부분 **숨은 상수가 아니라 sweep/제어/극한 변수**(τ, α, 감염률 r, 네트워크 크기 N — 설명 필드가 기호 자체)였다. 논문은 이들을 *값으로 고정하지 않고 변화시키며*, target_claim은 그 특정 극한/지점의 결과다. 즉 현재 게이트가 자유변수를 "치명적 누락"으로 오인해 재현 가능한 논문까지 차단하는 과차단이 있다.
- **목적**: 미명시 파라미터를 **free(재현이 자유롭게 정해도 됨)** vs **required-missing(논문이 줬어야 할 상수인데 없음)** 으로 구분해, required-missing만 게이트한다. anti-gaming 불변식 유지.

## 구성요소

### 1. 스키마 (`schemas.Parameter`)
- `free: bool = False` 추가. 상태 조합:
  - `stated=True` → 논문이 값 명시(정상; free 무의미).
  - `stated=False, free=True` → sweep/제어/극한 변수 → implementer가 선택, **게이트 비대상**.
  - `stated=False, free=False` → 필수 상수 누락 → **게이트 대상**.
- 기본 `free=False` → 하위호환: 기존 미명시 파라미터는 required로 간주(현행 동작 유지).

### 2. 추출기 1패스 확장 (`recipe_extractor`)
- parameters 형태에 `free:boolean` 추가.
- 지시(stated 설명에 이어): "값이 없으면(`stated:false`), 재현이 **자유롭게 정해도 되는 변수**(시스템 크기 N, realization/표본 수, 격자 크기, 논문이 변화시키는 축, N→∞ 같은 극한)면 `free:true`; 논문이 특정 값을 썼으나 본문에 안 적은 **필수 상수**면 `free:false`. 값이 명시된 경우 free는 무시(false)."

### 3. 게이트 수정 (`recipe_gate.gate_recipe`)
- `under_specified` 판정 입력을 `unstated_required = [p for p in recipe.parameters if not p.stated and not p.free]`로 변경. 기존 임계(`>=3` 또는 `>=2 and >=50%`)는 `unstated_required`에 적용.
- 분모(`n_params`)는 전체 파라미터 수 유지(비율 임계의 의미 보존).
- free는 카운트/메시지에서 제외 → 과차단 해소.

### 4. implementer 안내 (`implementer`)
- 블라인드 recipe에 free 표시가 그대로 전달됨. IMPLEMENT_INSTRUCTIONS에 한 줄 추가: "free=true 파라미터는 논문이 고정하지 않은 변수다 — 합리적 표준값(충분히 큰 시스템 크기, 충분한 realization 수)을 선택하라; target 결과는 점근/극한값이라 정확한 선택값에 둔감하다."
- `_blinded_recipe_json`은 그대로(파라미터 free/stated는 값이 아니므로 블라인딩 무관).

## anti-gaming
free/stated는 target 수치가 아님 → 블라인딩·echo critic·tolerance 불변 모두 유지.

## 비용·하위호환
- 추가 LLM 호출 0(추출 1패스에 흡수).
- `free` 기본 False → 기존 스키마/게이트 테스트 무영향(미명시는 여전히 required로 카운트).
- 검증 재실행은 추출기 프롬프트 변경 → recipe 재추출 필요(ingest cassette-hit; recipe+gate+reproduce 신규).

## 테스트 (FakeClient, 네트워크 없음)
- 스키마: `Parameter.free` 기본 False, True 수용.
- 추출기: 프롬프트에 "free" 요청 문구 포함; free 파라미터 파싱.
- 게이트: (a) free 미명시는 under_specified에서 제외, (b) required 미명시만 임계 카운트, (c) free 1개 + required 3개면 발동, free 다수+required 1개면 미발동, (d) 기존 under_specified 케이스(free 없음) 유지.
- implementer: free 안내 문구가 프롬프트에 포함.

## 검증 (실행)
dev 재실행(recipe부터) → `under_specified` 감소·`reached_reproduce` 증가 측정. **핵심 정직성 지표**: 새로 진입한 논문이 실제 재현(acceptable↑)되는가, 아니면 reproduce 단계 numeric_mismatch로 이동만 하는가. report_iter8 대비 비교, 비용 집계.

## 비목표
- ② 표적 재추출(required-missing 값 회수) — 이번 결과를 보고 별도 사이클.
- 그림/표 vision 값 추출 — 후속.
- free 판정의 결정적 규칙화(LLM 1패스 판단으로 충분; 휴리스틱 보강은 후속).
