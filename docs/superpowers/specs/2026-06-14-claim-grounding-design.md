# claim 그라운딩: PDF 추출 강화 + source_quote + 검증 critic

- **작성일**: 2026-06-14
- **대상**: Ingestor, schemas, Recipe Extractor, 신규 claim_critic, bench, CLI
- **배경**: claim 선택 품질이 재현 실패의 큰 축(iter5: claim_echoes_parameter 23, claim 출처 figure 46%·불명 20%). 개선책으로 (1) 각 claim에 verbatim 출처 인용(source_quote)을 요구하고 (2) recipe 단계에서 claim을 재검증해 drop·salvage하기로 승인됨. 그런데 verbatim 인용은 PDF에서 문장·표를 정확히 추출해야 가능한데, 현재 `page.get_text()`(정렬 없음)는 2단 조판을 뒤섞고 표 구조를 잃는다. 따라서 추출 강화가 선행 전제다.
- **목표**: born-digital arXiv PDF에서 구조화된 정확 텍스트를 얻고(추출 강화), 그 위에서 claim마다 verbatim 출처를 받아 검증·필터링한다. anti-gaming 불변식(블라인딩·echo critic·tolerance 불변)은 유지.

---

## Part A — PDF 추출 강화 (Tier 1: pymupdf4llm)

- 의존성: `pymupdf4llm` 추가(`pyproject.toml`). ML/GPU 불필요, 같은 MuPDF 엔진, 오프라인 동작 → CI 안전.
- `ingestor.ingest_pdf`:
  - 텍스트 채널을 `pymupdf4llm.to_markdown(doc, pages=[0..max_pages-1], page_chunks=True)`로 교체 → 페이지별 markdown(헤더·문단·표 인라인). 2단 읽기순서·표 구조 보존.
  - 페이지 이미지(150dpi PNG)는 **그대로 유지** — 멀티모달 LLM이 렌더 페이지를 읽어 추출 잡음을 보완.
  - pymupdf4llm 호출 실패/빈 결과 시 `page.get_text(sort=True)`로 폴백(정렬된 평문) — 견고성.
  - 프롬프트(INGEST_INSTRUCTIONS)는 그대로(이미 도메인 중립). user_parts 구성: 페이지별 `--- Page N ---` 텍스트(markdown) + 해당 이미지.
- 테스트: 기존 ingestor 테스트(작은 생성 PDF + FakeClient)가 계속 통과해야 함. pymupdf4llm가 생성 PDF에서도 동작; 폴백 경로 단위 테스트 추가(텍스트 없는 페이지 → get_text(sort=True)).

## Part B — source_quote 그라운딩 + claim 검증 critic

### B1. 스키마
- `TargetClaim.source_quote: str = ""` 추가(기본 "", 하위호환). 논문에서 그 값을 명시한 verbatim 문장/표 셀.

### B2. 추출기 프롬프트
- target_claims 형태에 `source_quote` 추가. 지시: 각 claim에 그 값을 명시한 **원문을 그대로 인용**; 인용 불가하면 그 claim을 넣지 말 것.

### B3. 퍼지 매칭 헬퍼
- `claim_critic.normalize_text(s)` / `quote_grounded(quote, page_text) -> bool`: 공백 run 축약, 소프트하이픈·줄바꿈 하이픈 제거, 유니코드 마이너스/리가처 정규화 후 substring. byte-exact를 요구하지 않아 추출 잡음에 의한 오탈락 방지. 빈 quote는 grounded=False.

### B4. 검증 critic (신규 `claim_critic.py`)
- `verify_claims(paper, recipe, llm) -> ClaimReview{kept: list[TargetClaim], dropped: list[{key, reason}]}`
  - **결정적 사전필터**: source_quote가 비었거나 PaperDoc 텍스트에 grounded되지 않으면 drop(`no_source_quote` / `quote_not_found`).
  - **회일괄 LLM 1콜**: PaperDoc 텍스트(이미지 제외, 비용 한정) + 남은 후보 claims를 주고 각 claim keep/drop 판정 — ⓐ 재현이 계산할 결과인가(입력 노브 아님), ⓑ source_quote가 그 값을 말하는가, ⓒ 인용이 그 키 수량을 가리키는가. `complete_model`로 스키마 강제. drop엔 사유(`is_input`/`value_mismatch`/`key_mismatch`).
  - critic이 값을 보지만 추출 단계(블라인딩 이전)라 implementer엔 유출 없음.
- `apply_review(recipe, review) -> recipe`(target_claims=kept).

### B5. 파이프라인 통합
- bench `run_paper` recipe 단계 = `extract_recipe` → `verify_claims` → 필터 recipe 저장 + `claims_review.json`(triage). 남은 claim 0이면 기존 `no_target_claims` 게이트로 자연 실패. 검증 LLM 호출도 cassette 경유(resume/cost 일관).
- 신규 CLI `repro verify-claims --paper --recipe [--out]`(수동 검사). 기존 `repro extract-recipe`는 raw 유지(테스트 무영향).

### B6. 비용·하위호환
- 논문당 LLM +1콜(PaperDoc 텍스트 컨텍스트). cassette로 재실행 저렴.
- 기존 recipe엔 source_quote 없음 → 기본 "" → bench 경로에서만 신규 검증 작동. 기존 스키마/추출기/CLI 테스트 무영향.

## 테스트 계획
- ingestor: pymupdf4llm 경로 + 폴백 경로(빈 텍스트 페이지) 단위 테스트, 기존 테스트 유지.
- schemas: source_quote 기본/수용.
- claim_critic: normalize/quote_grounded(공백·하이픈·유니코드 케이스), 사전필터 drop, LLM keep/drop(FakeClient), salvage, 전부 drop → kept 빈 목록.
- recipe_extractor: 프롬프트가 source_quote 요청, 파싱.
- bench: recipe 단계가 extract+verify 2콜(FakeClient 큐에 검증 응답 추가), claims_review.json 저장, 필터 recipe가 gate로 전달.
- CLI: verify-claims happy/err path.

## 비목표
- Marker/Nougat 등 GPU 신경망 추출(born-digital 코퍼스엔 불필요; scanned 폴백은 후속).
- source_quote의 byte-exact 검증(퍼지로 충분).
- claim 부분점수 가중 재설계(이미 별도 적용됨).
