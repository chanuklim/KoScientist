# Reproduction study: can Claude Code reproduce a `numeric_mismatch` paper?

**Date:** 2026-06-17
**Context:** iter15 dev run, the #1 failure category is `numeric_mismatch` (33 of 51 non-acceptable papers — "code runs but the number is outside tolerance"). Question: does the **compute** bottleneck (settled conclusion: fixed weak model `gpt-5.4-mini` can't do the math→code) close if a stronger agent (Claude Code) does the reproduction by hand? And can anything be applied to the codebase under the standing constraints (NO model upgrade, NO external data/code)?

**Representative paper:** `cond-mat_0008064` — Albert, Jeong & Barabási, *"Error and attack tolerance of complex networks"* (Nature 2000). iter15 result: **failed, 0/4 claims**.

## The 4 target claims and what gpt-mini did

| claim | paper | gpt-mini | why wrong (from its generated code) |
|---|---|---|---|
| exponential_fragmentation_threshold | 0.28 | 0.75 | computed the **random-failure** threshold of an ER ⟨k⟩=4 graph (correct physics for failure, wrong quantity) |
| scale_free_attack_fragmentation_threshold | 0.18 | 0.39 | built BA with **m=5 (⟨k⟩≈10)**, not the matched **⟨k⟩=4 (m=2)**; denser graph ⇒ higher attack threshold |
| internet_attack_fragmentation_threshold | 0.03 | 0.42 | substituted a **synthetic BA(6209)** for the **real Internet router topology** |
| www_attack_fragmentation_threshold | 0.067 | 0.46 | substituted a **synthetic BA(20000)** for the **real WWW graph (325,729 nodes)** |

## Claude Code reproduction

Method: generate matched ⟨k⟩=4 networks (ER with N=10⁴, L=2×10⁴; BA with m=2), then track the giant-component fraction S(f) under node removal via **reverse union-find** (add nodes back in reverse removal order — O(M·α(N))). Failure = random removal order; attack = initial-degree-descending order (as the paper specifies: "remove … in decreasing order of their connectivity"). fc = the f above which S/N ≤ 0.01. Averaged over 5 realizations, N=10⁴. Runtime: **0.4 s**.

```
network/mode                  fc(mean)   [min,max]   paper
ER (exp, <k>=4) failure          0.754   [0.73,0.77]  —   (= gpt-mini's 0.75; matches Molloy–Reed 1−1/(κ−1))
ER (exp, <k>=4) attack           0.388   [0.37,0.41]  —
BA (SF, m=2,<k>=4) attack        0.174   [0.17,0.19]  0.18  ✅  |err|=0.006 < tol 0.02
BA (SF, m=2,<k>=4) failure       0.853   [0.83,0.87]  —   (robust to random failure, as expected)
```

Script: `/tmp/repro_0008064.py` (reverse-union-find percolation; reproduced verbatim in the appendix of this study's session).

## Outcome — the 4 claims split into THREE distinct sub-causes

1. **Computable; the weak model failed on a definition/parameter error → Claude Code fixes it.**
   `scale_free_attack` = 0.18. gpt-mini used the wrong ⟨k⟩ (m=5) and a recalculated-degree attack; got 0.39. Matching ⟨k⟩=4 and initial-degree attack gives **0.174 → PASS**. This is the genuine "compute gap" — a more careful agent closes it.

2. **Under-specified / figure-read target → hard for ANY agent.**
   `exponential` = 0.28. A standard ⟨k⟩=4 exponential (ER) network gives **0.75 (failure) / 0.39 (attack)** — *neither is 0.28*. 0.28 corresponds to ⟨k⟩≈1.4, or is a finite-size figure reading specific to the authors' exact construction (not recoverable from "N=10⁴, L=2×10⁴"). Not cleanly reproducible.

3. **Needs the original dataset → excluded by constraint.**
   `internet` = 0.03 and `www` = 0.067 are the **real** Internet and WWW topologies. Any synthetic substitute (BA) cannot match them. "numeric_mismatch" here is really "needs external data."

So of 4 `numeric_mismatch` claims: **1 is a true compute gap a stronger agent closes, 1 is under-specified, 2 need the authors' data.**

## Assessment — can this be applied to the current codebase?

**The demonstrated fix is a stronger implementer.** What let Claude Code reproduce claim (1) was reasoning the weak model lacks: (a) identifying the quantity as the *attack* threshold, (b) reading N and L to set BA `m` so ⟨k⟩ matches, (c) a correct fc criterion. Encoding that = using a stronger reasoning model as the implementer (swap `OpenAIClient(gpt-5.4-mini)` → a Claude client). Mechanically trivial (the implementer is just an `LLMClient`), and demonstrably effective — **but it is exactly the MODEL UPGRADE the standing constraint forbids.** Within constraints: not applicable.

- We already tried the constraint-compatible version of injecting this reasoning as information — **iter15 definition enrichment** — and it did **not** fix such cases: even told the quantity's form, the weak model still mis-set `m` and computed the wrong quantity. Definition reaching the model ≠ the model implementing it correctly.
- An agentic write→run→inspect→fix loop on the *same* weak model is what iter8–iter14 effectively were; orchestration alone never moved the ceiling.

**The one constraint-compatible takeaway is classification, not repair.** This study shows `numeric_mismatch` is heterogeneous: {compute-capability, under-specified/figure-read, needs-authors'-data}. The codebase currently lumps all three together and burns the full 7-iteration reproduce budget on claims that are *unreproducible in principle* under the constraints (sub-causes 2 and 3). A `claim_critic` refinement could flag claims whose grounding names a **specific real dataset / named real network** (Internet, WWW, a figure-read value) and route them out of the reproduce path (like the existing `descriptive_fact` / `restates_param` filters) — saving budget and reporting honestly, without weakening any anti-gaming invariant. This does not raise the ceiling; it stops mis-attributing data/figure failures as compute failures.

**Bottom line:** Claude Code *can* reproduce the genuinely-computable claim that the pipeline got wrong (0.18) — confirming the bottleneck is implementer capability — but (i) capturing that means a model upgrade (excluded), and (ii) a large share of `numeric_mismatch` is under-specified or data-bound and unreachable by any constraint-compatible lever. iter13 remains the high-water mark; the realistic next lever is either relaxing the model-upgrade constraint (use Claude as implementer — highest leverage, demonstrated) or the honest-classification refinement above (budget/reporting, not ceiling).
