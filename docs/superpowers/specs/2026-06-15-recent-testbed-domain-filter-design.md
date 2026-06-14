# 최신 테스트베드 LLM 도메인 필터 — 정제 후 재실험 설계

- **작성일**: 2026-06-15
- **대상**: `scripts/build_seed_testbed.py`(도메인 필터 추가), `seed_recent/`(재생성), bench 재실행(코드 변경 0)
- **배경**: 최신(2024–2025) 테스트베드 실험(runs/bench_recent)에서 암기 편향 가설이 반증됐으나, **도메인 오염**(딥러닝/인프라/임상 논문이 제목 정규식을 통과)이 난이도를 비암기 요인으로 끌어올려 결론을 교란했다. 제목 정규식(`_ON_TOPIC`/`_OFF_TOPIC`)은 "network","resilien","cascad","threshold" 등 광의어로 인해 "cascaded convolutional network", "Resilient Training of DNNs", "Resilient Healthcare" 류를 걸러내지 못한다.
- **목적**: LLM 도메인 필터로 **고전 seed와 동일 도메인**(통계물리/네트워크과학: percolation·epidemic spreading·network robustness/cascade)만 남긴 정제 최신셋으로 암기 편향을 재측정한다.

## 구성요소

### 1. LLM 도메인 필터 (`scripts/build_seed_testbed.py`)
- `domain_filter(candidates: list, llm, batch_size: int = 40) -> list`:
  - 후보를 batch_size씩 나눠, 각 배치의 (index, title) 목록을 LLM에 제시.
  - 판정 기준(시스템 프롬프트): "이 논문이 통계물리/네트워크과학 — percolation, epidemic spreading, network robustness/cascades/interdependent networks — 분야인가? 딥러닝/신경망, 인프라·도시공학, 임상의학, 일반 ML 시스템은 NOT in-domain."
  - `repro.llm.complete_model`로 pydantic 스키마 강제: `{"verdicts": [{"index": int, "in_domain": bool}]}`.
  - in_domain=true인 후보만 보존. 누락 인덱스는 보수적으로 보존(드롭하지 않음 — 과탈락 방지).
- 입력은 **제목만**(저비용; 혼입 사례는 제목에서 명백). 초록은 비사용.
- LLM은 `CassetteClient(<out_dir>/cassettes, inner=OpenAIClient(config))` 경유 → 재실행 저렴, `--offline`이면 replay 전용.

### 2. collect 통합
- `--domain-filter` 플래그(기본 off → 기존 동작·기존 테스트 무영향).
- 켜지면 순서: 후보 수집 → **정규식 relevance + 연도 prefilter**(LLM 호출 절감) → `domain_filter`(LLM) → 인용 desc 랭킹 + target cap + filename.
- 비-LLM 경로(`select_candidates`)는 그대로 유지.

### 3. 재생성·재실행 (운영)
- `seed_recent/manifest.json`을 정제판으로 재생성(덮어쓰기) + `make_eval_split`로 split 재생성.
- PDF 재다운로드(`download`; 기존 파일 재사용, 새 논문만 받음).
- 기존 CLI로 **`runs/bench_recent_clean`** 에 bench 실행(노이즈판 `runs/bench_recent`는 비교용 보존).

### 4. 비교 (3-way)
고전(`runs/bench_dev/report_iter7.json`) vs 노이즈 최신(`runs/bench_recent/report.json`) vs 정제 최신(`runs/bench_recent_clean/report.json`).

## 성공 지표
- **1차: suspected_hardcode / reached paper.** 정제 후에도 고전 이상이면 "암기 편향 없음" 결론 견고; 고전보다 낮아지면 노이즈가 원인이었음.
- 보조: 평균 score·acceptable(도메인 정제로 난이도 교란↓ → 더 깨끗한 비교). numeric_mismatch.

## 테스트 (네트워크/LLM 없이)
- `domain_filter`: FakeClient로 in_domain 판정 적용, 배치 분할(>batch_size), 인덱스→후보 매핑, 누락 인덱스 보존.
- `select_candidates`·`collect` 비-LLM 경로 무영향(플래그 off 기본) — 기존 테스트 유지.

## 비용·범위
- 도메인 필터: 제목 배치 LLM 수 콜(저렴).
- bench 재실행: 정제로 편수가 100보다 적을 수 있음; from-ingest 라이브(이전 노이즈판 ~$2.4, 편수 비례). usage 로깅으로 집계.

## 비목표
- 초록 기반 필터(제목으로 충분; 필요 시 후속).
- 정규식 자체 재작성(LLM 필터가 정밀 단계를 담당; 정규식은 저렴한 prefilter로 유지).
- numeric_mismatch 공략(별도 사이클).
