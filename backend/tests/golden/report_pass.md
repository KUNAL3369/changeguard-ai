# ChangeGuard Release Report

**Decision: PASS**

- Project: Invoice Extraction
- Dataset: Invoices v1
- Baseline: baseline v1
- Candidate: candidate v2

## Summary

- Cases: 2
- Baseline cases: 2 succeeded, 0 with problems
- Candidate cases: 2 succeeded, 0 with problems
- Baseline field pass rate: 2/2
- Candidate field pass rate: 2/2
- Classifications: IMPROVED 0, UNCHANGED_PASS 2, UNCHANGED_FAIL 0, REGRESSION 0, EXECUTION_ERROR 0, MISSING_RESULT 0
- Regressions by severity: critical 0, high 0, medium 0, low 0

## Policy rules

| Rule | Result | Observed | Threshold | On fail |
| --- | --- | --- | --- | --- |
| evaluated_fields_present | PASS | 2 evaluated fields | 1 | fail |
| no_missing_results | PASS | 0 missing results | 0 | fail |
| no_critical_regression | PASS | 0 critical regressions | 0 | fail |

## Regressions

None.

## Improvements

None.

## Existing failures

None.

## Execution errors and missing results

None.

## Limitations

This report comes from deterministic field checks on the stated dataset. It does not guarantee correctness on documents outside the dataset.
