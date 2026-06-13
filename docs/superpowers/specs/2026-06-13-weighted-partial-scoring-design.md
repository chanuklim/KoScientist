# 가중 부분 점수 + 합격 등급 설계

- **작성일**: 2026-06-13
- **대상 모듈**: Verifier, Orchestrator, Recipe Extractor, Bench (score 채점 경로)
- **배경**: 현재 채점은 claim 단위 binary의 단순 비율(`passed/total`)이고, 논문 단위 "재현"은 score==1.0(전 claim 통과 + echo critic 통과) all-or-nothing이다. 70/30 벤치 결과 reproduce 도달 논문의 다수가 partial(dev 65%)이었는데, "claim 일부만 맞힘"과 "거의 다 맞힘"이 구분되지 않아 에이전트의 실제 능력과 개선 추이를 측정하기 어렵다. claim별 중요도도 반영되지 않아, headline 결과 하나를 놓친 논문과 보조 수치 하나를 놓친 논문이 같은 점수를 받는다.
- **목표**: (1) claim 중요도를 반영한 가중 score, (2) "사실상 재현"을 인정하는 부분 합격 등급을 도입하되, 기존 엄격한 reproduced(1.0) 정의와 안티게이밍 불변식(블라인딩, echo critic, tolerance 불변)을 보존한다.

---

## 1. 채점 모델 (가중 binary)

claim 1개의 합/불 판정은 **기존 binary 유지** — `_margin(produced, target)`이 `tolerance.value` 이내면 통과(경계 포함, IEEE-754 노이즈에 강함). 허용오차를 벗어난 정도에 따른 연속 부분 점수는 도입하지 않는다(tolerance 경계의 의미를 흐리고 감점 곡선이 자의적이므로).

논문 score는 단순 비율 대신 **가중 합산**으로 바꾼다:

```
score = Σ(weight_c  for c in claims if c.passed and not c.echoed)
      / Σ(weight_c  for c in claims)
```

claim이 하나도 없으면 score = 0.0 (기존과 동일).

### 가중치

importance 등급 → 가중치 매핑 (verifier 내 상수):

```python
_IMPORTANCE_WEIGHT = {"primary": 2.0, "secondary": 1.0}
```

모든 claim이 `primary`(기본값)이면 균등 가중이므로 가중 score는 기존 `passed/total`과 수치가 동일하다 → 하위호환.

---

## 2. 스키마 변경 (`src/repro/schemas.py`)

- `TargetClaim`에 필드 추가: `importance: Literal["primary", "secondary"] = "primary"`
  - 기본값 `primary`라서 importance 없는 기존 recipe는 균등 가중으로 동작.
- `ClaimVerdict`에 필드 추가:
  - `weight: float = 1.0` — 이 claim에 적용된 가중치(리포트·감사용)
  - `echoed: bool = False` — echo critic이 이 claim을 하드코딩으로 적발했는지
- `Verdict.status` 및 `ReproduceResult.status` 리터럴에 `"mostly_reproduced"` 추가.
  - 최종 집합: `reproduced | mostly_reproduced | partial | failed | unreproducible`
  - `unreproducible`은 기존대로 Orchestrator 전용(verify는 방출 안 함).

---

## 3. 논문 단위 status 등급

가중 score 기준 (verifier 내 상수 `_MOSTLY_THRESHOLD = 0.8`):

| status | 조건 |
|---|---|
| `reproduced` | score == 1.0 (전 claim 통과, echo 없음) |
| `mostly_reproduced` | 0.8 ≤ score < 1.0 |
| `partial` | 0 < score < 0.8 |
| `failed` | score == 0 (실행 실패 포함) |

`reproduced`는 여전히 "모든 claim을 정직하게 통과"만을 의미한다(엄격 정의 보존).

---

## 4. echo(하드코딩) 처리 — 안티게이밍

echo 탐지는 생성 소스 코드를 봐야 하므로 verifier가 직접 수행할 수 없다(verifier는 ExecutionResult + claims만 받음). 따라서:

- `verify(execution, claims, *, echoed_keys: set[str] = set())`로 시그니처 확장.
  - `echoed_keys`에 든 claim은 값이 허용오차 안이어도 `passed=False`, `echoed=True`로 기록되고 **가중 score 분자에서 제외**된다(분모에는 남음 → 점수 하락).
- Orchestrator는 실행 직후 `find_echoed_outputs(artifact, result.produced)`로 echoed_keys를 구해 `verify(..., echoed_keys=set(echoed))`에 전달.
- echo가 하나라도 감지되면 해당 attempt의 `failure_class = "suspected_hardcode"`로 표기(triage 신호 유지).
- 결과 성질:
  - 일부 claim만 하드코딩 → 그 claim 0점이라 0.8(mostly)을 넘기기 어려움. 정직하게 계산된 나머지는 점수 인정.
  - 전부 하드코딩 → score 0 → failed.
  - "reproduced(1.0)는 echo 없음"이 자연히 성립(echoed claim은 failed로 떨어지므로 1.0 불가) → 기존의 별도 reproduced-거부 분기 불필요.
- CLI `verify`는 `echoed_keys` 없이 호출 → 기본 빈 집합 → 기존 동작 유지(단, status에 mostly가 새로 나올 수 있음).

---

## 5. 수리 루프 동작 (`src/repro/orchestrator.py`)

- 조기 종료(early return)는 **full `reproduced`(score 1.0)에서만**. 에이전트가 예산 내에서 완전 재현을 끝까지 시도하게 한다. `mostly_reproduced`는 멈춤 신호가 아니라 "실패가 아님"의 등급일 뿐.
- 예산 소진 시 best executed attempt를 보고(기존 로직). best 비교는 가중 `verdict.score`로 수행 → mostly 논문이 자연히 best로 선택됨.
- echo 처리가 verify로 흡수되므로, 기존의 `if verdict.status == "reproduced": echoed = ...; if echoed: suspected_hardcode` 분기는 다음으로 단순화:
  - 실행 ok이면 echoed 계산 → verify에 전달 → verdict가 이미 echo 반영.
  - echoed 비어있지 않으면 attempt.failure_class를 `suspected_hardcode`로 설정.
  - `verdict.status == "reproduced"`면 즉시 reproduced 반환.
- `_classify()`는 numeric_mismatch 등 기존 분류 유지하되, echo 감지 시 suspected_hardcode가 우선.

---

## 6. recipe 추출 프롬프트 (`src/repro/recipe_extractor.py`)

- target_claims 스키마 설명에 `importance: 'primary'|'secondary'` 추가 요청.
  - primary = 논문의 headline/핵심 수치 결과, secondary = 보조·파생·예시 수치.
  - 미지정 시 스키마 기본값 primary.
- importance는 수치 값이 아니므로 블라인딩과 무관(`_blinded_recipe_json`은 계속 value/tolerance만 제거; importance는 implementer에 전달하지 않아도 무방하므로 기존 `{key, units, source}` 직렬화 유지).

---

## 7. 벤치 집계·리포트 (`src/repro/bench.py`)

- `_REPRO_OUTCOMES`에 `mostly_reproduced` 추가.
- `BenchReport.repro_outcomes`/`repro_rates`가 5개 status를 모두 집계.
- "acceptable rate" = (reproduced + mostly_reproduced) / reached_reproduce를 리포트 텍스트/md에 표기(실용 합격 지표).
- 기존 score 평균·분포 통계는 가중 score로 자동 반영(필드명 불변).

---

## 8. 하위호환 및 테스트

- importance 기본 `primary`(균등 가중) → 기존 `tests/test_verifier.py` 9개 전부 수치·status 무변경 통과(0.8 경계를 건드리는 기존 테스트 없음; 0.5 partial 유지, 1.0 reproduced 유지).
- `verify`의 `echoed_keys` 기본 빈 집합 → 기존 호출부(CLI verify, 기존 orchestrator 테스트의 직접 호출) 무변경.
- 신규 테스트:
  - 가중 score: primary/secondary 혼합 시 분자·분모 계산.
  - mostly_reproduced 등급: 0.8 경계 포함/미만 매핑.
  - echo-as-failure: echoed_keys 든 claim이 값 일치에도 failed·score 제외, 일부 echo로는 mostly 불가.
  - importance 추출: 프롬프트가 importance를 요청하고 파싱됨(FakeClient).
  - 기존 orchestrator의 suspected_hardcode 시나리오를 새 흐름(verify 흡수)에 맞게 갱신.
- `ReproduceResult.status` 리터럴 확장에 따른 직렬화 라운드트립 확인.

---

## 비목표

- 연속(거리 기반) 부분 점수 — claim별은 binary 유지.
- importance를 3등급 이상으로 세분화 — primary/secondary 2등급으로 충분(YAGNI).
- mostly_reproduced에서의 조기 종료(예산 절약) — 완전 재현 우선 정책 유지.
- 가중치 비율·임계값의 런타임 설정화 — 상수로 두고 필요 시 후속.
