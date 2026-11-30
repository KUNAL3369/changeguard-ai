# ChangeGuard Release Report

**Decision: FAIL**

- Project: Invoice Extraction
- Dataset: Invoices v1
- Baseline: baseline v1
- Candidate: candidate v2
- Dataset: synthetic (generated sample data)
- Candidate latency: 1400 ms
- Candidate estimated cost: 0.0140

## Summary

- Cases: 6
- Baseline cases: 6 succeeded, 0 with problems
- Candidate cases: 4 succeeded, 2 with problems
- Baseline field pass rate: 4/6
- Candidate field pass rate: 1/4
- Classifications: IMPROVED 1, UNCHANGED_PASS 0, UNCHANGED_FAIL 1, REGRESSION 2, EXECUTION_ERROR 1, MISSING_RESULT 1
- Regressions by severity: critical 1, high 1, medium 0, low 0

## Policy rules

| Rule | Result | Observed | Threshold | On fail |
| --- | --- | --- | --- | --- |
| evaluated_fields_present | PASS | 4 evaluated fields | 1 | fail |
| no_missing_results | FAIL | 1 missing results | 0 | fail |
| no_critical_regression | FAIL | 1 critical regressions | 0 | fail |

## Regressions

| Case | Field | Severity | Expected | Baseline | Candidate | Reason |
| --- | --- | --- | --- | --- | --- | --- |
| z-critical | total_amount | critical | 1180.00 | 1180.00 | 1200.00 | value_mismatch |
| a-high | vendor_name | high | Northstar Supplies | Northstar Supplies | Northstar | value_mismatch |

## Improvements

- b-improved / currency: baseline failed (value_mismatch), candidate passed

## Existing failures

Count: 1

## Execution errors and missing results

- d-execution: candidate execution failed
- e-missing: candidate is missing

## Limitations

This report comes from deterministic field checks on the stated dataset. It does not guarantee correctness on documents outside the dataset.
