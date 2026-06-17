# LLM temperature parameterization + the empirical finding that temp=0 does NOT determinize gpt-5.4-mini

**Date:** 2026-06-18

## What was added (latest logic)

The pipeline never set a sampling temperature — every LLM call used the API default. This change parameterizes it:

- **LLM layer (`llm.py`):** `complete_json(..., *, temperature=None)` on the protocol and all three clients (`OpenAIClient`, `FakeClient`, `CassetteClient`); `complete_model(..., *, temperature=None)` threads it. `OpenAIClient` passes `temperature` to `chat.completions.create` only when set. **Cassette hash is backward-compatible:** temperature is added to the key only when not `None`, so cassettes recorded before this change (and any `temperature=None` call) still replay; a set temperature gets a distinct key (so a temp A/B records separate entries).
- **Per-call-site (`temperature=0.0`):** ingestor, recipe_extractor, claim_critic, planner — extraction / judgment / planning, where deterministic intent and faithfulness are wanted.
- **Implementer (`implementer.py`):** the one site where sampling diversity could help the repair/diversify loop — temperature is configurable via `REPRO_IMPLEMENTER_TEMP` (default `None` = API choice), enabling an exploration-vs-determinism A/B without touching code.
- 13 unit tests pin the threading, the backward-compatible cassette hash, the per-temperature replay, and each call site's value. Full suite green (294).

## The finding — measured, not assumed

The headline rationale for `temp=0` on extraction was "make extraction deterministic → kill the re-extraction noise that confounds every iteration comparison." **This is empirically false for `gpt-5.4-mini`.**

Two live extractions of the same paper (`cond-mat_0001393`) at `temperature=0.0` produced *different* recipes (different claim keys: `bond_percolation_sigma`/`site_percolation_pc_example` vs `bond_sigma`/`site_tau_fit`). A 3×3 stability check on the same paper:

| sampling | distinct claim-key sets (of 3) | mean pairwise Jaccard |
|---|---|---|
| `temperature=0.0` | 3 / 3 | **0.22** |
| `temperature=None` (default) | 3 / 3 | **0.35** |

`temp=0` is **not** more stable than the default — if anything slightly less, within n=3 noise. Modern LLM APIs are not bit-deterministic even at `temp=0` (batched-inference FP nondeterminism, routing). 

**Conclusion:** the re-extraction noise that has confounded nearly every dev-iteration comparison is **model-inherent instability on the claim-extraction task** (the weak model selects/names different claims each run), **not a temperature artifact.** `temp=0` does not fix it.

## Implications

- The real levers against re-extraction noise are **caching/pinning extraction** (cassettes already do this when the prompt is unchanged) or a **stronger/more stable model** — not temperature. Code comments at each call site were corrected to state this honestly; `temp=0` is kept only as the conventional deterministic-intent default (harmless).
- A clean performance measurement must **hold recipes fixed** and vary only reproduce — confirmed necessary, since extraction cannot be made deterministic via temperature.
- The implementer temperature A/B (`REPRO_IMPLEMENTER_TEMP` ∈ {0, 0.4, 0.8}) remains worth running — it measures the *acceptable-rate* effect of generation diversity, a separate question from determinism — but expectations are tempered: temperature barely moves extraction, and an earlier observation (different generated code → same score) suggests diversity does not readily unlock new passes for this weak model.

## Status

Variance measurement (fixed recipes, reproduce ×3 per split, dev + held-out test, this branch's code) was set up but is being **moved to a faster server** to run at scale. This branch carries the external-dataset claim filter + the temperature parameterization above.
