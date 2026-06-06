# STEM 논문 재현 에이전트 — 설계 문서

- **작성일**: 2026-06-05
- **모듈명**: Paper Reproduction Engine (가칭)
- **상위 비전**: "검증 가능한 AI Scientist" — 모든 주장에 실행 가능한 검증 경로를 자동 생성·실행하는 closed-loop 시스템 (`paper_analysis.html` 참조)
- **이 모듈의 역할**: STEM 논문(PDF)이 주어지면 에이전트가 **from scratch**로 코드를 구현하여 논문의 핵심 실험을 재현하고, 핵심 수치를 허용오차 내에서 맞췄는지 자동 판정한다.

---

## 1. 범위와 핵심 제약 (확정)

| 항목 | 결정 |
|------|------|
| **분야 범위 (MVP)** | 계산과학 시뮬레이션 (물리/화학/생물). math↔code 매핑 중심 |
| **입력 조건** | 논문 PDF만 제공. 원본 저자 코드 없이 from-scratch 구현 |
| **성공 판정** | 핵심 수치(target claims)를 지정 허용오차 내 재현. 자동·정량 채점 |
| **실행 환경** | GPU 포함 중규모 허용 (격리 샌드박스) |
| **자율성** | 수치 불일치 수리(repair)는 예산 내 완전 자율. 종료 시 attempt log 제출 |

**비목표 (Non-goals, MVP):**
- 실험데이터 기반 STEM 전반(웻랩·원천 데이터 의존)은 제외
- 멀티에이전트 토론(Generate-Debate-Evolve)은 후속 단계. 단, 모듈 경계는 향후 에이전트 승격이 가능하도록 설계
- 그래프에서의 수치 추출은 best-effort (표/본문 수치 우선)

---

## 2. 아키텍처 — 선형 파이프라인 + 닫힌 수리 루프

6개 모듈이 타입이 명확한 직렬화 스키마로만 통신한다. 각 모듈은 독립적으로 테스트 가능하며, 향후 각각을 자율 에이전트로 승격할 수 있다.

```
                    ┌─────────────────────────────────────────┐
                    │      Orchestrator (수리 루프 컨트롤러)      │
                    └─────────────────────────────────────────┘
                          │         │        │         │
  PDF ─▶ ① Ingestor ─▶ ② Recipe ─▶ ③ Implementer ─▶ ④ Executor ─▶ ⑤ Verifier ─▶ Verdict
                        Extractor     (math→code)      (Sandbox)     (수치 대조)
                           │                                            │
                      [Human 검토]                                 불일치 ▲ 수리 피드백
                                                                        (②/③로 되돌림)
```

| # | 모듈 | 입력 → 출력 | 한 줄 책임 |
|---|------|------------|-----------|
| ① | **Ingestor** | PDF → `PaperDoc` | 텍스트·수식(LaTeX)·표·그림 캡션 구조화 추출 |
| ② | **Recipe Extractor** | `PaperDoc` → `ReproductionRecipe` | 지배방정식·수치기법·파라미터·검증 대상 수치 추출. **핵심 모듈** |
| ③ | **Implementer** | `Recipe` → `CodeArtifact` | math→code 변환, 실행 가능 코드 + 결과 출력 계약 생성 |
| ④ | **Executor** | `CodeArtifact` → `ExecutionResult` | 격리 샌드박스에서 실행, 자원 한도, 로그·결과 수집 |
| ⑤ | **Verifier** | `ExecutionResult` + targets → `Verdict` | 산출 수치 ↔ target 허용오차 대조, 항목별 합/불 |
| — | **Orchestrator** | 전체 상태 관리 | 오류·불일치 진단 후 ②/③ 재실행, 예산 한도 강제 |

### 핵심 설계 원칙

1. **결과 출력 계약 (output contract)**: Implementer가 생성하는 코드는 반드시 `results.json`에 recipe의 target 키와 일치하는 명명된 수치를 기록한다. 검증이 임의 stdout 파싱에 의존하지 않도록 분리한다. 불변식: `CodeArtifact.output_keys == {c.key for c in Recipe.target_claims}`.
2. **모든 중간 산출물 직렬화**: `PaperDoc`/`Recipe`/`CodeArtifact`/`ExecutionResult`/`Verdict`를 디스크에 저장 → 사람 검토 가능, 중단 후 재개(resumable) 가능.
3. **사람 검토 체크포인트**: ② Recipe Extractor 직후, 컴퓨팅을 태우기 전에 recipe를 사람이 검토(선택적으로 게이트).

---

## 3. 데이터 계약 (스키마)

모든 모듈 간 통신은 아래 스키마(pydantic 등)로만 이루어진다.

```python
PaperDoc:
  paper_id, title
  sections: {problem, methods, numerical_scheme, results, ...}
  equations: [{id, latex, context}]
  tables:    [{id, caption, rows}]
  figures:   [{id, caption, extracted_values?}]   # 그래프 수치(best-effort)

ReproductionRecipe:                                # ← 사람 검토 대상
  governing_model:   str                           # 지배방정식/물리모델 서술
  numerical_method:  str                           # 이산화·솔버·적분기
  parameters:        {name: {value, units}}        # 초기·경계조건 포함
  inputs:            [{name, source, how_to_obtain}]  # 데이터셋/입력
  target_claims:     [TargetClaim]                 # 재현 검증 대상
  assumptions:       [str]                          # 논문에 없어 추정한 부분(명시)
  confidence:        {field: low|med|high}          # 추출 확신도

TargetClaim:
  key:        str        # 예: "critical_threshold_exponential"
  value:      float
  units:      str
  tolerance:  {type: rel|abs, value: 0.05}
  source:     str        # "Fig 2, transition point" / "Table 1, row 3"

CodeArtifact:
  files:        {path: content}
  entrypoint:   str
  env_spec:     {python, deps[], gpu: bool}
  output_keys:  [str]    # == target_claims.key (불변식)

ExecutionResult:
  status:       ok | runtime_error | timeout | infra_error
  produced:     {key: value}     # results.json 파싱 결과
  logs:         {stdout, stderr}
  artifacts:    [path]
  resource_use: {wall_time, gpu_mem}

Verdict:
  per_claim:    [{key, target, produced, passed, error_margin}]
  score:        float            # 통과 claim 비율
  status:       reproduced | partial | failed | unreproducible
  report:       str
```

**설계 의도:**
- `assumptions` / `confidence`: 논문에 명시되지 않아 에이전트가 추정한 부분을 드러내도록 강제 → "조용한 실패" 방지, 사람 검토 지원.
- `output_keys == target_claims.key`: Implementer와 Verifier가 동일 키 집합을 공유하도록 계약으로 결속.

---

## 4. 수리 루프 & 오류 처리

실패를 종류별로 구분해 서로 다른 수리 액션으로 라우팅한다.

| 실패 종류 | 신호 | 수리 액션 | 되돌아가는 곳 |
|----------|------|----------|--------------|
| **A. 추출 모호/누락** | `confidence=low`, `assumptions` 다수 | 사람 질의 or 논문 재독해 | ② Recipe |
| **B. 구현 버그** | `runtime_error` (스택트레이스) | 에러 로그 기반 코드 수정 | ③ Implementer |
| **C. 수치 불일치** | 실행 성공인데 `passed=false` | 파라미터·수치기법 가설 수정 | ③ (또는 ②) |
| **D. 인프라 실패** | `infra_error`, `timeout` | 재시도 / 자원 상향 / 한도 보고 | ④ Executor |
| **E. 재현 불가** | 예산 소진 or 정보 근본 부족 | **정직하게 "unreproducible" 판정** | 종료 |

```
실행 → Verifier
  ├─ reproduced ──────────────▶ 성공 종료
  ├─ runtime_error ──▶ [B] 코드 수정 ──┐
  ├─ numeric mismatch ▶ [C] 가설 수정 ─┤── 예산 남음? ──▶ 재실행
  ├─ infra ──────────▶ [D] 재시도 ─────┘        │
  └─ 예산 소진 ───────────────────────────────▶ [E] unreproducible 보고
```

### 안전장치

1. **명시적 예산**: `max_iterations`, `max_wall_time`, `max_cost`. 하나라도 소진 시 루프 강제 종료.
2. **가설 로그 (attempt log)**: 각 시도마다 `{무엇을 바꿨나, 왜, 결과}` 기록. 동일 수정 반복 방지 + 추론 경로 검토 가능.
3. **조용한 실패 금지**: tolerance 임의 확대·결과 위조 금지. Verifier는 recipe의 원본 tolerance를 **변경 불가(immutable)**로 잠근다. 못 맞추면 `partial`/`unreproducible`로 정직 보고.

**자율성 정책 (MVP)**: C(수치 불일치) 수리는 예산 내 **완전 자율**. 종료 시 attempt log를 산출물로 제출한다.

---

## 5. 테스트 & 시드 벤치마크

### A. 모듈별 골든 테스트 (결정론적)
- **Ingestor**: 알려진 PDF → 기대 `PaperDoc` 구조(수식·표 개수, 섹션 분류)
- **Recipe Extractor**: 손라벨 정답 recipe와 대조(target_claims 일치도)
- **Verifier**: 합성 `ExecutionResult` 주입 → tolerance 경계값 합/불 정확성 (최우선, 결정론적)
- **Executor**: 자명한 프로그램(예: `results.json`에 `energy=42` 기록) 실행 → 계약대로 수집되는지

### B. End-to-End 시드 벤치마크
지표: **재현율**(reproduced 비율), 부분 재현율, 평균 수리 반복 횟수, 평균 비용/시간.

**첫 시드 논문 (확정):**
- **"Network robustness and fragility: Percolation on random graphs"**
  Callaway, Newman, Strogatz, Watts (2000), `arXiv:cond-mat/0007300`
- 특성: 생성함수(generating function) 기반 해석적 논문, 4페이지·그림 2개. CPU 경량(GPU 불필요).
- math→code 매핑: 임의 차수분포에 대한 자기일관(self-consistency) 방정식 풀이.
- target claims 후보: 그림 2의 percolation 임계 문턱값, 거대성분 크기 곡선의 특정 지점 값(지수/멱법칙 차수분포별).
- 선정 이유: math→code가 깔끔하고 수치가 명확한 **green-path 첫 주자**. 첫 목표는 이 1편의 end-to-end `reproduced` 완주.

**원칙**: 시드 논문은 쉬운 것부터 난이도 순. 1편 완주가 5편을 어설프게 도는 것보다 가치 있다. green path 확보 후 수리 루프가 필요한 논문으로 확장.

---

## 6. 기술 선택 (제안)
- 언어: Python. 스키마: pydantic. 직렬화: JSON(디스크).
- LLM: Claude (Recipe 추출 / Implementer / 수리 진단).
- 샌드박스: 격리 컨테이너(Docker GPU passthrough 또는 원격 샌드박스). AI 생성 코드 격리 실행.
- 오케스트레이션: 경량 상태기계 (무거운 프레임워크 지양).

---

## 7. 미해결/후속 결정 사항
- 그래프 수치 추출 자동화 깊이 (MVP: best-effort, 표/본문 우선)
- 사람 검토 체크포인트를 강제 게이트로 둘지 vs 선택으로 둘지
- 샌드박스 구체 구현체(Docker self-host vs 원격 서비스)
- 시드 벤치마크 확장 논문 목록(green path 확보 후 선정)
