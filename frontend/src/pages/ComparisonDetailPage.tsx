import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  ApiClientError,
  type Classification,
  type ComparisonView,
  type RegressionResultView,
  type Severity,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { StatusBadge } from "../components/StatusBadge";

const PAGE_SIZE = 50;

interface RunStatsSummary {
  cases_total?: number;
  cases_succeeded?: number;
  cases_problem?: number;
  fields_total?: number;
  fields_passed?: number;
}

export function ComparisonDetailPage() {
  const { comparisonId = "" } = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const { api } = useAuth();

  const severity = (searchParams.get("severity") ?? "") as Severity | "";
  const classification = (searchParams.get("classification") ?? "") as Classification | "";
  const field = searchParams.get("field") ?? "";
  const testCase = searchParams.get("test_case") ?? "";
  const offset = Math.max(0, Number(searchParams.get("offset") ?? "0") || 0);

  const [comparison, setComparison] = useState<ComparisonView | null>(null);
  const [rows, setRows] = useState<RegressionResultView[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const updateFilter = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) {
      next.set(key, value);
    } else {
      next.delete(key);
    }
    if (key !== "offset") {
      next.delete("offset");
    }
    setSearchParams(next);
  };

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [comp, regPage] = await Promise.all([
        api.getComparison(comparisonId),
        api.listRegressions(comparisonId, {
          severity: severity || undefined,
          classification: classification || undefined,
          field: field.trim() || undefined,
          test_case: testCase.trim() || undefined,
          limit: PAGE_SIZE,
          offset,
        }),
      ]);
      setComparison(comp);
      setRows(regPage.items);
      setTotal(regPage.total);
    } catch (err) {
      setError(
        err instanceof ApiClientError && err.status === 404
          ? "Comparison not found or not accessible."
          : err instanceof ApiClientError
            ? err.message
            : "Failed to load comparison"
      );
    } finally {
      setLoading(false);
    }
  }, [api, comparisonId, severity, classification, field, testCase, offset]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  if (loading && !comparison) return <p role="status">Loading comparison...</p>;
  if (error || !comparison) {
    return (
      <div className="alert alert-error" role="alert">
        {error ?? "Comparison not found"}
      </div>
    );
  }

  const summary = comparison.summary as {
    case_count?: number;
    baseline?: RunStatsSummary;
    candidate?: RunStatsSummary;
    counts?: Record<string, number>;
    regressions_by_severity?: Record<string, number>;
  };

  const bFieldsPassed = summary.baseline?.fields_passed ?? 0;
  const bFieldsTotal = summary.baseline?.fields_total ?? 0;
  const cFieldsPassed = summary.candidate?.fields_passed ?? 0;
  const cFieldsTotal = summary.candidate?.fields_total ?? 0;
  const regressionsCount = summary.counts?.REGRESSION ?? 0;
  const criticalCount = summary.regressions_by_severity?.critical ?? 0;
  const improvedCount = summary.counts?.IMPROVED ?? 0;
  const execErrors = summary.counts?.EXECUTION_ERROR ?? 0;
  const missingResults = summary.counts?.MISSING_RESULT ?? 0;

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <div>
            <p className="muted" style={{ margin: 0 }}>
              <Link to={`/projects/${comparison.project_id}/comparisons`}>Back to comparisons</Link>
            </p>
            <h1 style={{ margin: "0.25rem 0" }}>
              Comparison <span className="mono">{comparison.id.slice(0, 8)}…</span>
            </h1>
            <p className="muted" style={{ margin: 0 }}>
              Dataset: <span className="mono">{comparison.dataset_version_id}</span> · Baseline Run:{" "}
              <span className="mono">{comparison.baseline_run_id.slice(0, 8)}…</span> · Candidate
              Run: <span className="mono">{comparison.candidate_run_id.slice(0, 8)}…</span>
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <Link
              className="btn btn-primary"
              to={`/comparisons/${comparison.id}/decision`}
            >
              Release Decision &amp; Report
            </Link>
          </div>
        </div>

        <div className="grid-4">
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="muted">Baseline Pass Rate</div>
            <strong>
              {bFieldsPassed}/{bFieldsTotal} fields
            </strong>
          </div>
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="muted">Candidate Pass Rate</div>
            <strong>
              {cFieldsPassed}/{cFieldsTotal} fields
            </strong>
          </div>
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="muted">Regressions (Critical)</div>
            <strong>
              {regressionsCount} ({criticalCount} critical)
            </strong>
          </div>
          <div className="card" style={{ marginBottom: 0 }}>
            <div className="muted">Improved / Errors / Missing</div>
            <strong>
              {improvedCount} / {execErrors} / {missingResults}
            </strong>
          </div>
        </div>
      </div>

      <div className="card">
        <h2>Field regressions &amp; changes ({total})</h2>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
            gap: "0.6rem",
            marginBottom: "1rem",
          }}
        >
          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="filter-severity">Severity</label>
            <select
              id="filter-severity"
              value={severity}
              onChange={(e) => updateFilter("severity", e.target.value)}
            >
              <option value="">All severities</option>
              <option value="critical">critical</option>
              <option value="high">high</option>
              <option value="medium">medium</option>
              <option value="low">low</option>
            </select>
          </div>

          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="filter-classification">Classification</label>
            <select
              id="filter-classification"
              value={classification}
              onChange={(e) => updateFilter("classification", e.target.value)}
            >
              <option value="">All classifications</option>
              <option value="REGRESSION">REGRESSION</option>
              <option value="IMPROVED">IMPROVED</option>
              <option value="UNCHANGED_PASS">UNCHANGED_PASS</option>
              <option value="UNCHANGED_FAIL">UNCHANGED_FAIL</option>
              <option value="EXECUTION_ERROR">EXECUTION_ERROR</option>
              <option value="MISSING_RESULT">MISSING_RESULT</option>
            </select>
          </div>

          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="filter-field">Field</label>
            <input
              id="filter-field"
              value={field}
              onChange={(e) => updateFilter("field", e.target.value)}
              placeholder="e.g. total_amount"
            />
          </div>

          <div className="field" style={{ marginBottom: 0 }}>
            <label htmlFor="filter-case">Test case UUID</label>
            <input
              id="filter-case"
              value={testCase}
              onChange={(e) => updateFilter("test_case", e.target.value)}
              placeholder="Filter by test_case UUID"
            />
          </div>
        </div>

        {rows.length === 0 ? (
          <p className="muted">No comparison rows match the current filters.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Test Case</th>
                  <th>Field</th>
                  <th>Classification</th>
                  <th>Severity</th>
                  <th>Explanation</th>
                  <th>Detail</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.test_case_id.slice(0, 8)}…</td>
                    <td className="mono">{r.field_path}</td>
                    <td>
                      <StatusBadge value={r.classification} />
                    </td>
                    <td>{r.severity ? <StatusBadge value={r.severity} /> : "—"}</td>
                    <td>{r.explanation}</td>
                    <td>
                      <Link
                        className="btn"
                        to={`/comparisons/${comparison.id}/cases/${r.test_case_id}?field=${encodeURIComponent(r.field_path)}`}
                      >
                        Inspect
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {total > PAGE_SIZE && (
          <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.75rem", alignItems: "center" }}>
            <button
              type="button"
              className="btn"
              disabled={offset === 0}
              onClick={() => updateFilter("offset", String(Math.max(0, offset - PAGE_SIZE)))}
            >
              Previous
            </button>
            <span className="muted">
              Showing {offset + 1}–{Math.min(offset + PAGE_SIZE, total)} of {total}
            </span>
            <button
              type="button"
              className="btn"
              disabled={offset + PAGE_SIZE >= total}
              onClick={() => updateFilter("offset", String(offset + PAGE_SIZE))}
            >
              Next
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
