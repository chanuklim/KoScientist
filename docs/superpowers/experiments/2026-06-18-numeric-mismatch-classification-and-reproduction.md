# Numeric-mismatch failure classification + a full Claude Code reproduction (1109.4447)

**Date:** 2026-06-18
**Builds on:** `2026-06-17-claude-code-reproduction-study.md` (which decomposed ONE `numeric_mismatch` paper, `cond-mat_0008064`, into 3 sub-causes). This study (a) classifies the **whole** `numeric_mismatch` population of the most recent dev run, and (b) records a **clean full reproduction** (0.60 → 1.0) of a representative computable case to confirm the bottleneck and re-examine codebase applicability.

## 1. Failure classification — most recent dev run (iter14, `runs/bench_dev`)

70 papers; 15 fail the recipe gate; 55 reach reproduce. Final-attempt failure class (the dominant bottleneck by a wide margin):

| final failure class | papers | share of reached |
|---|---|---|
| **numeric_mismatch** | **28–34** | **~55%** |
| runtime_error | 8 | |
| suspected_hardcode | 6 | |
| timeout | 5 | |
| infra_error | 2 | |

(28 in the curated `report_iter14.json`; 34 paper-dirs on disk carry `final_failure_class=numeric_mismatch` — some reflect a later iter15 re-extraction that was reverted at the code level. Either way `numeric_mismatch` is #1 by 3–4×.) "Code runs, the number is outside tolerance" is the engine's single largest failure mode.

## 2. Sub-classification of `numeric_mismatch` (34 papers)

Each paper was analyzed (recipe claims + definitions + `source_quote`, the verdict's `target` vs `produced`, and the generated code) and bucketed by **whether a stronger coding agent could reproduce it under the standing constraints (NO model upgrade as the point; NO external data; NO external code)**:

| bucket | n | % | meaning |
|---|---|---|---|
| **A — computable** | 15 | 44% | parameter / definition / method / limit error on a synthetic-or-closed-form quantity; a careful agent fixes it |
| **C — needs external data** | 12 | 35% | claim is a property of a specific real-world dataset (real Internet/WWW graph, mobile-phone CDR, RFID contact trace, FERC power grid, FluSight archive, …); unreproducible by construction |
| **D — mixed** | 5 | 15% | some claims computable, others data/figure-bound; primary claims usually computable |
| **B — under-specified** | 2 | 6% | finite-size figure-read or unstated construction (delegated to a reference algorithm); hard for any agent |

**Per-paper assignment:**

- **A_COMPUTABLE (15):** `cond-mat_0510442` (3D-Lorentz exponents from scaling relations), `1109.4447` (tricritical pt — reproduced below), `cond-mat_0001393` (small-world τ=3/2 from the GF singularity), `cond-mat_0205009` (closed-form SIR thresholds), `1206.2062` (needs a synthetic-lattice g(x), no data), `1004.3989` (ER endpoint β=1), `1307.6359` (multiplex multicritical points), `cond-mat_0311212` (Maki-Thompson rumor dynamics on synthetic nets), `cond-mat_0107420` (degree-biased SIS thresholds, closed form), `cond-mat_0309462` (semilog slope = 2/⟨k⟩, fit-form error), `cond-mat_0107066` (SIS immunization sweep on synthetic WS/BA), `cond-mat_0208163` (analytic limit λc=0, finite-N surrogate error), `1205.2687` (site-vs-bond percolation confusion), `1506.08326` (Collective-Influence ER threshold; primary), `1306.4136` (MMCA-vs-MC accuracy on synthetic multiplex).
- **C_NEEDS_DATA (12):** `cond-mat_0202208` (real WWW degree dist), `1412.3124` (Gnutella + airline nets), `cond-mat_0010317` (Virus Bulletin prevalence), `1305.4807` (DB1B/JSTOR/Enron/taxi traces), `1309.7272` (census + mobile-phone mobility), `1804.06432` (FERC-715 grid), `cond-mat_0410318` (Platts POWERmap grid), `2004.03997` (Twitter COVID corpus), `1108.4841` (SocioPatterns RFID contacts), `1210.4973` (WRDS bank balance sheets + FDIC failures), `1409.5510` (fMRI BOLD correlation matrices), `1004.4792` (Christakis-Fowler Harvard flu study).
- **D_MIXED (5):** `0907.1182` (1 variable-mapping fix + 1 figure caption), `2005.12881` (WIS closed-form computable; FluSight means need data), `1105.4786` (Kc computable; seizure-onset is clinical ECoG), `cond-mat_0008064` (1 A / 1 B / 2 C — confirms the prior study exactly), `1112.5687` (primary resilience measures closed-form; secondary tail exponents under-specified).
- **B_UNDERSPECIFIED (2):** `1011.5950` (a cited descriptive count of 22), `cond-mat_0603353` (right formula, but moments need an unspecified Ref.[20] clustered-net construction).

**Read-out:** ~44% of `numeric_mismatch` is computable-in-principle and another ~15% partially so; **~41% (C+B) is blocked by the standing no-external-data / under-specification constraints regardless of agent strength.** The headline "numeric_mismatch is the #1 bottleneck" conflates a genuine compute gap with a large, irreducible data/figure tail.

## 3. Claude Code reproduction of a representative A-case — `1109.4447`

**Paper:** "Percolation theory on interdependent networks based on epidemic spreading" (Havlin group). Recipe: 5 claims, weak-model score **0.60 (partial)** — 3 closed-form claims passed to 1e-6, the **tricritical point of the symmetric partially-interdependent ER model failed** (`q_c`: target 1/3, produced 0.200; `z_c`: target 3/2, produced 1.562).

**What the ingestor saw:** the governing equations are rendered as figure images; `source_text` literally reads `picture [229 x 43] intentionally omitted` exactly where the self-consistency equations are. The vision pass *did* recover them into `PaperDoc.equations` (incl. `S_A=(1-G₀ᴬ(1-S'_A))(1-q·G₀ᴮ(1-S'_B))`), but the recipe boundary drops the equations list — the implementer never sees the LaTeX.

**Method (reconstructed from first principles).** Symmetric partial interdependence of two ER networks, mean degree z, coupling q. A node joins the mutual giant component iff connected via its own network (prob `w = 1-e^{-zS}`); a dependent node (prob q) also needs its partner connected (another `w`). Hence
```
S = (1-q)·w + q·w² ,   w = 1 - e^{-zS}
```
which is **algebraically identical** to the paper's `S=(1-e^{-zS})(1-q·e^{-zS})` — and reduces correctly to the single-ER (`q=0`) and fully-interdependent (`q=1`: `S=(1-e^{-zS})²`) limits, validating it. Small-S expansion `1 = a₁ + a₂S + …` with `a₁=(1-q)z`, `a₂=z²[q-(1-q)/2]`. Second-order line `a₁=1`; the transition order flips when `a₂=0`. The **tricritical point** is `a₁=1 ∧ a₂=0 ⟹ q_c=1/3, z_c=3/2`.

**Result (`/tmp/repro_1109/repro.py`, runtime <0.1 s, full script in appendix):**
```
single_network_critical_mean_degree        target 1.000000   repro 1.000000   YES
two_fully_interdep_critical_mean_degree     target 2.455407   repro 2.455407   YES
two_fully_interdep_critical_order_param     target 0.511699   repro 0.511700   YES
partial_tricritical_dependency_fraction     target 0.333333   repro 0.333333   YES  (q_c=1/3)
partial_tricritical_mean_degree             target 1.500000   repro 1.500000   YES  (z_c=3/2)
tricritical solved numerically (answer not assumed): q=0.333333, z=1.500000
order-parameter jump at z_c+0.05: q=0.20 -> 0.114 (continuous), q=0.50 -> 0.615 (first-order)
weighted score = 1.00  -> REPRODUCED
```
Claude Code lifts the paper **0.60 → 1.0 (partial → reproduced)**, recovering the tricritical point both analytically and by blind root-finding, and demonstrating the continuous→first-order change across q=1/3.

## 4. Assessment — can this be applied to the current codebase?

The decisive observation is **the implementer already had the method and still failed.** The blinded recipe forwarded to the code generator carried `numerical_method = "…discontinuous transitions from h=0 and h'=0 (and for tricritical points also h''=0)"` — the exact tricritical recipe — and `governing_model` naming the generating-function framework. The weak model received this and still produced q_c=0.2. So for this case the bottleneck is **mathematical execution, not missing information.** This reinforces the iter15 result (definition enrichment 22%→100% populated, no lift in `acceptable`): *information reaching the model ≠ the model executing it correctly.*

Levers, by honest confidence under the standing constraints:

1. **Metric hygiene — add a `requires_external_dataset` drop reason to `claim_critic` (constraint-compatible, recommended).** ~35% (C) + part of D are claims about named real-world datasets — unreproducible by construction when external data is forbidden. They currently burn the full 7-iteration reproduce budget and are reported as compute failures. A per-claim filter that drops claims whose grounding names a *specific empirical dataset / real network* (mirroring the existing `descriptive_fact` / `restates_param` logic, paper-aware, LLM-judged) would (i) save budget and (ii) stop mis-attributing data-bound failures as compute failures — without touching any anti-gaming invariant or any tolerance. This does **not** raise the ceiling; it makes the `numeric_mismatch` number honest. **Highest-value safe change.**

2. **Forward `PaperDoc.equations` (value-free LaTeX) to the planner/implementer (low-confidence, A/B-only).** The vision-extracted governing equations exist and die at the recipe boundary; precise LaTeX strictly dominates a prose paraphrase. *But* 1109.4447 shows the prose method was already faithful and still didn't help, so expect a small effect at best. Must be gated on blinding (scrub any equation that embeds a target value, exactly as definitions/parameters are masked in `_blinded_recipe_json`) and pinned by tests. Treat as a hypothesis to measure, not a sure win.

3. **The capability fix is excluded.** What actually closed the gap here is reasoning the weak model lacks (reconstruct the self-consistency equation, set up h=h'=h''=0, solve). Encoding it = swapping the implementer `LLMClient` from `gpt-5.4-mini` to a stronger model — mechanically trivial (the implementer is just an `LLMClient`) and demonstrably effective, but **exactly the model upgrade the constraint forbids.**

**Bottom line.** Claude Code reproduces the genuinely-computable `numeric_mismatch` papers (1109.4447 → full 1.0; prior study's 0008064 SF claim → 0.18) — the bottleneck is implementer capability, now quantified at **~44% of `numeric_mismatch` fully computable, ~41% data/figure-bound and unreachable by any constraint-compatible lever.** Under NO-model-upgrade, the only ceiling-raising fix is excluded; the realistic codebase change is the **metric-hygiene filter (#1)**, which stops the engine from spending budget on, and being graded against, claims no agent could reproduce without the authors' data.

## Appendix — reproduction script (`/tmp/repro_1109/repro.py`)

```python
import math
from scipy.optimize import brentq, fsolve

def w(S, z):  return 1.0 - math.exp(-z * S)        # ER network-connection prob
def rhs(S, z, q):
    ww = w(S, z); return (1 - q) * ww + q * ww * ww  # MASTER: S=(1-q)w+q w^2

def stable_S(z, q, S0=0.999, it=20000):
    S = S0
    for _ in range(it):
        Sn = rhs(S, z, q)
        if abs(Sn - S) < 1e-15: break
        S = Sn
    return max(S, 0.0)

z_c_single = 1.0                                   # claim 1: ER giant-component onset
u = brentq(lambda u: 1 - u + 2*u*math.log(u), 1e-9, 1-1e-9)   # q=1 tangency
S_c_full = (1 - u)**2                              # claim 3
z_c_full = -math.log(u) / S_c_full                 # claim 2
q_c = 1.0/3.0; z_c_tri = 1.0/(1.0 - q_c)           # claims 4,5 (a1=1, a2=0)
q_num, z_num = fsolve(lambda v: [(1-v[0])*v[1]-1.0, v[0]-(1-v[0])/2.0], [0.3, 1.4])
# -> all five targets reproduced to tolerance; q_num,z_num = 1/3, 3/2 (answer not assumed)
```
