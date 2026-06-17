# 외부 데이터셋 의존 claim 필터 + drop 사유 리포트 집계 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 합성망/closed-form으로 대체 불가능한 특정 실측 데이터셋에 묶인 target_claim을 `claim_critic`이 `requires_external_dataset` 사유로 제외하고, 그 규모를 벤치 리포트에 집계한다.

**Architecture:** 기존 `claim_critic.verify_claims`의 단일 LLM VERIFY 패스에 보수적 기준 (e)와 새 사유 토큰을 추가(스키마·코드구조 변경 없음). `bench.aggregate`가 paper별 `claims_review.json`의 drop 사유를 합산해 `BenchReport.claim_drop_reasons`로 노출. anti-gaming 불변식(tolerance·blinding·echo critic) 무손상 — 원리상 재현 불가능한 claim만 제거(기존 `descriptive_fact`와 동일 성격).

**Tech Stack:** Python, Pydantic, pytest, FakeClient(네트워크 없음). venv: `.venv/`.

Spec: `docs/superpowers/specs/2026-06-18-external-dataset-claim-filter-design.md`.

## File Structure

- Modify `src/repro/claim_critic.py` — `VERIFY_SYSTEM` 프롬프트에 기준 (e) + 사유 토큰 추가.
- Modify `tests/test_claim_critic.py` — drop / keep-guard / prompt-pin 테스트 3개.
- Modify `src/repro/bench.py` — `BenchReport.claim_drop_reasons` 필드, `aggregate()` 집계, `render_text()` 출력 줄.
- Modify `tests/test_bench_report.py` — 집계 + 렌더 테스트 1개.

---

### Task 1: claim_critic — `requires_external_dataset` 기준 (e)

**Files:**
- Modify: `src/repro/claim_critic.py:71-90` (`VERIFY_SYSTEM`)
- Test: `tests/test_claim_critic.py`

- [ ] **Step 1: Write the failing tests**

`tests/test_claim_critic.py` 끝에 추가:

```python
# --- requires_external_dataset (e) ---

def test_external_dataset_criterion_in_prompt():
    from repro.claim_critic import VERIFY_SYSTEM
    assert "requires_external_dataset" in VERIFY_SYSTEM
    assert "synthetic" in VERIFY_SYSTEM  # conservative guard: keep synthetic/closed-form claims


def test_external_dataset_claim_dropped():
    paper = _paper("On the real Internet router-level map (6209 nodes) the attack threshold is 0.03.")
    recipe = _recipe([_claim("internet_attack_threshold", 0.03, "attack threshold is 0.03")])
    llm = FakeClient([_verify_response([
        {"key": "internet_attack_threshold", "keep": False, "reason": "requires_external_dataset"},
    ])])
    review = verify_claims(paper, recipe, llm)
    assert review.kept == []
    assert review.dropped[0]["reason"] == "requires_external_dataset"


def test_synthetic_model_claim_kept_despite_real_validation():
    # ER threshold is computable from a synthetic network; keep it even though the
    # paper also confirmed it on a real map. (conservative-guard regression pin)
    paper = _paper("The ER percolation threshold p_c = 0.25, also confirmed on a real router map.")
    recipe = _recipe([_claim("er_pc", 0.25, "percolation threshold p_c = 0.25")])
    llm = FakeClient([_verify_response([{"key": "er_pc", "keep": True, "reason": ""}])])
    review = verify_claims(paper, recipe, llm)
    assert [c.key for c in review.kept] == ["er_pc"]
    assert review.dropped == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/pytest tests/test_claim_critic.py::test_external_dataset_criterion_in_prompt -v`
Expected: FAIL — `assert "requires_external_dataset" in VERIFY_SYSTEM` is False (token not yet in prompt). (The other two pass already since FakeClient returns the verdicts verbatim; this step proves the prompt-pin test drives the change.)

- [ ] **Step 3: Add criterion (e) + reason token to `VERIFY_SYSTEM`**

In `src/repro/claim_critic.py`, replace the `VERIFY_SYSTEM` assignment (lines 71-90) with:

```python
VERIFY_SYSTEM = (
    "You audit candidate reproduction target_claims against the paper text. For each "
    "claim decide keep=true only if ALL hold: (a) it is a quantity the paper COMPUTED, "
    "measured, or reported as a RESULT (not an input the reproduction would SET); "
    "(b) the paper actually states this numeric value; (c) it describes the quantity "
    "named by the key; (d) it is the paper's OWN computed or measured result, not a "
    "descriptive fact about a cited study or dataset (e.g. a cited work's network size, "
    "a dataset's sample count, a reported hardware/CPU time); (e) reproducing this value "
    "does NOT require a specific named real-world dataset that no synthetic network or "
    "first-principles/closed-form computation can substitute — e.g. a real measured "
    "network topology, an empirical contact/mobility/communication trace, or "
    "survey/registry/clinical/financial records. For (e), KEEP quantities computable "
    "from synthetic networks or closed form even when the paper ALSO validated them on "
    "real data; when unsure whether a synthetic substitute exists, KEEP. Each candidate "
    "has a quote_found flag: when it is false the "
    "source_quote was not located verbatim (the extractor may have paraphrased) — do "
    "NOT auto-reject; instead verify the value directly against the paper text and keep "
    "it if the paper genuinely reports this result. "
    "Each candidate also has restates_param: when non-empty, the claim's value "
    "equals that input parameter — set keep=false, reason=is_input ONLY if the claim "
    "is genuinely an input the reproduction sets; keep it if the paper COMPUTES it as "
    "a result that merely coincides with (or is duplicated as) that parameter. "
    "Otherwise keep=false with a short reason "
    "(is_input | value_mismatch | key_mismatch | descriptive_fact | requires_external_dataset). "
    "Reply with a single JSON object."
)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/pytest tests/test_claim_critic.py -v`
Expected: PASS (all, including the 3 new tests).

- [ ] **Step 5: Commit**

```bash
git add src/repro/claim_critic.py tests/test_claim_critic.py
git commit -m "feat: claim_critic drops external-dataset-bound claims (requires_external_dataset)"
```

---

### Task 2: bench report — `claim_drop_reasons` 집계

**Files:**
- Modify: `src/repro/bench.py` (`BenchReport` 237-253, `aggregate` 272-343, `render_text` 346-370)
- Test: `tests/test_bench_report.py`

- [ ] **Step 1: Write the failing test**

`tests/test_bench_report.py` 끝에 추가:

```python
def test_aggregate_counts_claim_drop_reasons(tmp_path):
    (tmp_path / "bench_meta.json").write_text(json.dumps({"split": "dev"}))
    base_stages = {
        "ingest": StageRecord(status="ok"), "recipe": StageRecord(status="ok"),
        "gate": StageRecord(status="ok"), "reproduce": StageRecord(status="ok"),
    }
    _write(tmp_path, "p1", PaperStatus(
        paper_key="p1", arxiv_id="a/1", split="dev", stages=base_stages,
        repro_status="partial", score=0.5, iterations=1,
        attempt_failure_classes=["numeric_mismatch"], final_failure_class="numeric_mismatch",
    ), extra_files={"claims_review.json": json.dumps({"kept": [], "dropped": [
        {"key": "internet_pc", "reason": "requires_external_dataset"},
        {"key": "cited_size", "reason": "descriptive_fact"},
    ]})})
    _write(tmp_path, "p2", PaperStatus(
        paper_key="p2", arxiv_id="a/2", split="dev", stages=base_stages,
        repro_status="failed", score=0.0, iterations=1,
        attempt_failure_classes=["numeric_mismatch"], final_failure_class="numeric_mismatch",
    ), extra_files={"claims_review.json": json.dumps({"kept": [], "dropped": [
        {"key": "www_pc", "reason": "requires_external_dataset"},
    ]})})

    report = aggregate(tmp_path)
    assert report.claim_drop_reasons == {"descriptive_fact": 1, "requires_external_dataset": 2}
    assert "requires_external_dataset=2" in render_text(report)
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `.venv/bin/pytest tests/test_bench_report.py::test_aggregate_counts_claim_drop_reasons -v`
Expected: FAIL — `AttributeError: 'BenchReport' object has no attribute 'claim_drop_reasons'`.

- [ ] **Step 3: Add the `claim_drop_reasons` field to `BenchReport`**

In `src/repro/bench.py`, in the `BenchReport` class add (after the `incomplete` field, line 253):

```python
    incomplete: list[str]  # no terminal state (interrupted mid-run)
    # claim_critic drops tallied across all papers (claims_review.json); default keeps
    # legacy report JSON loadable.
    claim_drop_reasons: dict[str, int] = Field(default_factory=dict)
```

- [ ] **Step 4: Tally drops in `aggregate()`**

In `aggregate()`, add an accumulator next to `gate_reasons` (after line 278):

```python
    gate_reasons: dict[str, int] = {}
    claim_drop_reasons: dict[str, int] = {}
```

Inside `for s in statuses:`, immediately after the `per_stage_wall` update loop and BEFORE `if s.failure_stage is not None:` (after line 289), add:

```python
        try:
            review = json.loads((bench_dir / s.paper_key / "claims_review.json").read_text())
            for d in review.get("dropped", []):
                reason = d.get("reason", "rejected")
                claim_drop_reasons[reason] = claim_drop_reasons.get(reason, 0) + 1
        except (FileNotFoundError, json.JSONDecodeError):
            pass
```

In the `return BenchReport(...)` call, add (after `incomplete=sorted(incomplete),`, line 342):

```python
        incomplete=sorted(incomplete),
        claim_drop_reasons=dict(sorted(claim_drop_reasons.items())),
```

- [ ] **Step 5: Surface in `render_text()`**

In `render_text()`, after the `gate_reasons` block (after line 352):

```python
    if report.gate_reasons:
        lines.append("gate reasons: " + ", ".join(f"{k}={v}" for k, v in report.gate_reasons.items()))
    if report.claim_drop_reasons:
        lines.append("claim drops (claim_critic): "
                     + ", ".join(f"{k}={v}" for k, v in report.claim_drop_reasons.items()))
```

(`render_markdown` embeds `render_text` output verbatim at line 397, so the markdown report shows the line automatically — no separate change.)

- [ ] **Step 6: Run the test to verify it passes**

Run: `.venv/bin/pytest tests/test_bench_report.py::test_aggregate_counts_claim_drop_reasons -v`
Expected: PASS.

- [ ] **Step 7: Run the full bench-report suite (no regressions)**

Run: `.venv/bin/pytest tests/test_bench_report.py -v`
Expected: PASS (including `test_report_json_roundtrip` — the default keeps legacy JSON loadable).

- [ ] **Step 8: Commit**

```bash
git add src/repro/bench.py tests/test_bench_report.py
git commit -m "feat: bench report aggregates claim_critic drop reasons (claim_drop_reasons)"
```

---

### Task 3: Full suite verification

- [ ] **Step 1: Run the entire test suite**

Run: `.venv/bin/pytest -q`
Expected: all green (no network; FakeClient/cassettes only). Confirms no anti-gaming test (`test_implementer_blinding.py`, `test_critic.py`, `test_verifier.py`) regressed — none were touched.

## Self-Review

**Spec coverage:**
- 구성요소 1 (claim_critic 기준 (e) + 사유) → Task 1. ✓
- 구성요소 2 (BenchReport.claim_drop_reasons + aggregate + render) → Task 2. ✓
- 구성요소 3 (테스트 4개: drop / keep-guard / prompt-pin / report 집계) → Task 1 (3개) + Task 2 (1개). ✓
- 보수 가드(프롬프트 명시 + 합성망-keep 회귀 핀) → Task 1 Step 3 프롬프트 문구 + `test_synthetic_model_claim_kept_despite_real_validation` + prompt-pin이 "synthetic" 검사. ✓
- 불변식 무손상 → Task 3가 전 스위트로 확인; tolerance/blinding/echo critic 코드 미변경. ✓

**Placeholder scan:** 없음 — 모든 스텝에 실제 코드/명령/기대출력 포함.

**Type consistency:** 사유 토큰 `requires_external_dataset`가 프롬프트·drop 테스트·report 집계 테스트에서 동일 문자열. `claim_drop_reasons: dict[str, int]`가 필드·집계·테스트에서 일치. `_write`/`_verify_response`/`_paper`/`_claim`/`_recipe` 헬퍼는 기존 테스트 파일에 이미 존재.
