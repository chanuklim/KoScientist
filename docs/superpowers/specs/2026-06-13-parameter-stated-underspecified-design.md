# 파라미터 값 추출 + under-specified 게이트 설계

- **작성일**: 2026-06-13
- **대상**: Recipe Extractor, schemas, recipe_gate
- **배경**: dev-70 final baseline 분석 결과, 재현 실패의 최대 원인은 모델 능력이 아니라 **재현성 격차**였다. 48/48 논문이 코드는 정상 실행되지만 numeric_mismatch가 지배적(최종 attempt 31편). recipe의 parameters가 값이 아니라 산문 설명("global tolerance factor")으로 추출되고, reached 논문 평균 4.9개의 assumption(추측)으로 빈칸을 메워 결과가 정답에서 벗어난다.
- **목표**: (레버1) 파라미터를 구체 숫자값으로 추출하고 논문이 명시하지 않은 것을 명시적으로 표시한다. (레버2) 핵심 파라미터가 다수 미명시인 논문을 reproduce 예산을 태우기 전에 `under_specified`로 게이트에서 분류해, "추측해서 틀리는" 논문을 정직하게 격리하고 reproduce 지표 오염을 막는다.

## 레버 1 — Parameter.stated

- `schemas.Parameter`에 `stated: bool = True` 추가 (기본 True → 하위호환).
  - 논문이 값을 명시: `value`=숫자 문자열, `stated=true`.
  - 미명시: `stated=false`, `value`엔 짧은 설명(추측값 금지).
  - `value`는 계속 문자열("1.0","exponential","[1,2,3]" 표현 위해).
- `recipe_extractor`의 EXTRACT_INSTRUCTIONS:
  - parameters 스키마를 `{name, value, units, stated}`로 변경.
  - 지시 추가: 각 파라미터의 **구체 숫자값을 논문 본문/표에서** 가져오고, 논문에 없으면 `stated:false`로 표시하며 **값을 지어내지 말 것**.
- 블라인딩 영향 없음(파라미터는 target_claim 값이 아님). `_blinded_recipe_json`은 변경하지 않는다.

## 레버 2 — recipe_gate `under_specified`

- `gate_recipe`에 규칙 추가: 미명시 파라미터(`stated=false`) 수가 임계치 이상이면 `under_specified` 사유로 실패.
- 임계 규칙(상수로 분리):
  - `unstated = [p for p in parameters if not p.stated]`
  - 발동: `len(unstated) >= _MIN_UNSTATED_ABS(=3)` **또는** `(len(unstated) >= 2 and len(unstated) >= _MIN_UNSTATED_FRAC(=0.5) * len(parameters))`
  - details: 미명시 파라미터 이름 나열.
- under_specified는 기존 게이트 사유와 동일하게 동작: gate 단계 실패 → bench에서 reproduce 분모 제외, `gate_reasons["under_specified"]`에 자동 집계. tolerance는 절대 건드리지 않음.
- assumptions 개수는 신호로 쓰지 않는다(모든 논문이 ~5개라 변별력 없음). 미명시 파라미터라는 새 신호만 사용.

## 하위호환·테스트

- 기존 recipe엔 `stated` 없음 → 기본 True → 미명시 0 → `under_specified` 미발동. 기존 schemas/recipe_gate/추출기 테스트 무영향.
- 신규 테스트:
  - schemas: `Parameter.stated` 기본 True, false 수용.
  - recipe_gate: 절대 임계(3개)·비율 임계(2/3)·미발동(전부 stated, 또는 미명시 1개) 케이스, details에 이름 포함.
  - recipe_extractor: 프롬프트가 "stated"와 구체값 지시를 포함하고, stated=false 파라미터를 파싱.
- bench/report: gate_reasons를 그대로 집계하므로 코드 변경 불필요.

## 비목표

- under_specified 임계의 런타임 설정화(상수로 충분).
- 미명시 파라미터를 implementer가 어떻게 다룰지 별도 처리(이미 blinded recipe로 전달되며, 게이트에서 걸러진 논문은 reproduce에 가지 않음).
- assumptions·confidence 기반 under-specified 판정(YAGNI; 파라미터 신호가 더 직접적).
