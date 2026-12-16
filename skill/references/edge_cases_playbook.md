# Edge Cases & Ambiguity Handling Playbook

Experimental datasets frequently exhibit structural defects. Detect them explicitly, apply the safe fallback below, and document the impact in `uncertainty` / `confirmation_items`—never silently drop or fabricate data.

## 1. Missing Data (`NaN`, blank cells, truncated traces, missing sheets/files)
- **Detection**: `n_missing > 0`, `nan_count > 0`, truncated x-range relative to cohort median `x_max`.
- **Action**: Report exact missingness rate per column/group/curve. Use pairwise-valid or explicit complete-case subsets and state `n_used / n_total`. Do NOT impute missing wet-lab measurements or silently extrapolate truncated curves.

## 2. Inconsistent Units or Method Definitions
- **Detection**: Header unit variations (`mg/mL` vs `ug/mL`, `N` vs `kN`, `mm` vs `m`), MATLAB script scaling factors disagreeing with workbook headers, or PDF Methods differing from workbook calculations by `10^k`.
- **Action**: Flag exact discrepancy (`source_A`, `source_B`, `ratio`, `page/cell`). Retain the ambiguity explicitly rather than silently choosing one convention unless a primary unit is unambiguously proven; if reporting conditional interpretations under both conventions, label both clearly.

## 3. Insufficient Replicates (`n < 3`)
- **Detection**: Any group of independent units with `n < 3` (`insufficient_replicates` flag).
- **Action**: Suppress parametric outlier claims (Z-score / t-test) on that subgroup; report individual raw values, median/range only, and flag limited precision (`cannot_separate_outlier_from_natural_variance`). Plan independent repeats from the target precision, available variance evidence and resources. Do not assert a universal sufficient count.

## 4. Missing or Incomplete Controls
- **Detection**: No blank/negative/positive/baseline control group found, or control has `n < 2` or fails baseline sanity.
- **Action**: State clearly what baseline is missing. If using cohort robust median as a provisional internal reference envelope, label it `provisional_cohort_baseline_not_true_control` so downstream reviewers do not mistake relative deviation for absolute accuracy.

## 5. Out-of-Range, Censored, or Saturated Readings
- **Detection**: Tokens like `<LOD`, `<LOQ`, `>ULOQ`, `ND`, `SAT`, `OVR`, or flatline plateaus (`saturation_fraction >= 0.02`) at instrument min/max bounds.
- **Action**: Keep censored/saturated counts separate from continuous numeric summaries (never coerce `<LOD` to `0` silently without noting sensitivity). Treat bounds as one-sided only where sign and measurement physics justify it. Otherwise retain the observation and mark slope or area indeterminate.

## 6. Conflicting Cross-Source Values or Conclusions
- **Detection**: Raw workbook recomputation disagrees with summary sheet, MATLAB script output disagrees with CSV table, or PDF paper claims significance/threshold unsupported by raw primary data.
- **Action**: Preserve both numbers side by side with exact provenance (`raw_recomputed` vs `reported_summary` vs `paper_text`), quantify absolute & relative delta, list plausible reconciliation hypotheses, and assign an executable verification step + expert confirmation item.
