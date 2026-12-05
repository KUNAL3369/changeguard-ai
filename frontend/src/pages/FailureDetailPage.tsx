import { useCallback, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  ApiClientError,
  resolveTrustedDownloadUrl,
  type CaseResultView,
  type ComparisonView,
  type FieldEvaluationView,
  type RegressionResultView,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { StatusBadge } from "../components/StatusBadge";

function formatValueState(val: unknown, state?: string): string {
  if (state === "absent") return "(absent)";
  if (val === null || state === "null") return "(null)";
  if (val === undefined) return "(absent)";
  return typeof val === "string" ? val : JSON.stringify(val);
}

function evidenceStatus(fe?: FieldEvaluationView): "VERIFIED" | "UNVERIFIED" | "NOT_PROVIDED" {
  if (!fe || !fe.evidence) return "NOT_PROVIDED";
  return fe.evidence_verified ? "VERIFIED" : "UNVERIFIED";
}

export function FailureDetailPage() {
  const { comparisonId = "", testCaseId = "" } = useParams();
  const [searchParams] = useSearchParams();
  const highlightedField = searchParams.get("field") ?? "";
  const { api } = useAuth();

  const [comparison, setComparison] = useState<ComparisonView | null>(null);
  const [regressions, setRegressions] = useState<RegressionResultView[]>([]);
  const [baselineCase, setBaselineCase] = useState<CaseResultView | null>(null);
  const [candidateCase, setCandidateCase] = useState<CaseResultView | null>(null);
  const [documentId, setDocumentId] = useState<string | null>(null);
  const [pdfLink, setPdfLink] = useState<{ url: string; expiresIn: number } | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const comp = await api.getComparison(comparisonId);
      setComparison(comp);

      const [regPage, baseRes, candRes, dsCases] = await Promise.all([
        api.listRegressions(comparisonId, { test_case: testCaseId, limit: 100 }),
        api.listRunResults(comp.baseline_run_id, { limit: 200 }),
        api.listRunResults(comp.candidate_run_id, { limit: 200 }),
        api.getDatasetCases(comp.dataset_version_id),
      ]);
      setRegressions(regPage.items);
      setBaselineCase(baseRes.items.find((r) => r.test_case_id === testCaseId) ?? null);
      setCandidateCase(candRes.items.find((r) => r.test_case_id === testCaseId) ?? null);
      setDocumentId(dsCases.find((c) => c.test_case_id === testCaseId)?.document_id ?? null);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load failure detail");
    } finally {
      setLoading(false);
    }
  }, [api, comparisonId, testCaseId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleFetchPdf = async () => {
    if (!documentId) return;
    setError(null);
    try {
      const cap = await api.getDocumentDownloadUrl(documentId);
      setPdfLink({ url: resolveTrustedDownloadUrl(cap.url, api.baseUrl), expiresIn: cap.expires_in });
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to get PDF download link");
    }
  };

  if (loading) return <p role="status">Loading failure detail...</p>;
  if (error || !comparison) {
    return (
      <div className="alert alert-error" role="alert">
        {error ?? "Failure detail unavailable"}
      </div>
    );
  }

  const baseFields = new Map(
    (baselineCase?.field_evaluations ?? []).map((fe) => [fe.field_path, fe])
  );
  const candFields = new Map(
    (candidateCase?.field_evaluations ?? []).map((fe) => [fe.field_path, fe])
  );

  return (
    <div>
      <div className="card">
        <div className="card-header">
          <div>
            <p className="muted" style={{ margin: 0 }}>
              <Link to={`/comparisons/${comparison.id}`}>Back to comparison</Link>
            </p>
            <h1 style={{ margin: "0.25rem 0" }}>
              Case failure detail <span className="mono">{testCaseId.slice(0, 8)}…</span>
            </h1>
            {highlightedField && (
              <p className="muted" style={{ margin: 0 }}>
                Focused field: <span className="mono">{highlightedField}</span>
              </p>
            )}
          </div>
          {documentId && (
            <button type="button" className="btn" onClick={() => void handleFetchPdf()}>
              Open source PDF
            </button>
          )}
        </div>

        {pdfLink && (
          <div className="alert alert-info" role="status">
            On-demand PDF link (expires in {pdfLink.expiresIn}s, not stored):{" "}
            <a href={pdfLink.url} target="_blank" rel="noopener noreferrer">
              View Invoice PDF
            </a>
          </div>
        )}

        {(baselineCase?.execution_error || candidateCase?.execution_error) && (
          <div className="alert alert-warn" role="alert">
            {baselineCase?.execution_error && (
              <div>
                <strong>Baseline execution error:</strong> {baselineCase.execution_error}
              </div>
            )}
            {candidateCase?.execution_error && (
              <div>
                <strong>Candidate execution error:</strong> {candidateCase.execution_error}
              </div>
            )}
          </div>
        )}
      </div>

      <div className="card">
        <h2>Field evaluations &amp; evidence</h2>
        {regressions.length === 0 ? (
          <p className="muted">No comparison rows found for this test case.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Classification / Severity</th>
                  <th>Expected</th>
                  <th>Baseline Actual</th>
                  <th>Candidate Actual</th>
                  <th>Candidate Evidence</th>
                </tr>
              </thead>
              <tbody>
                {regressions.map((row) => {
                  const bFe = baseFields.get(row.field_path);
                  const cFe = candFields.get(row.field_path);
                  const evStatus = evidenceStatus(cFe);
                  const ev = cFe?.evidence as { page?: number; quote?: string } | null | undefined;
                  return (
                    <tr
                      key={row.id}
                      style={
                        row.field_path === highlightedField
                          ? { background: "var(--brand-soft)" }
                          : undefined
                      }
                    >
                      <td className="mono">
                        <strong>{row.field_path}</strong>
                      </td>
                      <td>
                        <StatusBadge value={row.classification} />{" "}
                        {row.severity && <StatusBadge value={row.severity} />}
                        <div className="muted" style={{ marginTop: "0.25rem" }}>
                          {row.explanation}
                        </div>
                      </td>
                      <td className="mono">
                        {formatValueState(cFe?.expected_value ?? row.details.expected)}
                      </td>
                      <td className="mono">
                        {formatValueState(
                          bFe?.actual_value ?? row.details.baseline_actual,
                          bFe?.actual_state
                        )}
                      </td>
                      <td className="mono">
                        {formatValueState(
                          cFe?.actual_value ?? row.details.candidate_actual,
                          cFe?.actual_state
                        )}
                        {cFe?.failure_reason && (
                          <div className="muted">Reason: {cFe.failure_reason}</div>
                        )}
                      </td>
                      <td>
                        <StatusBadge value={evStatus} />
                        {ev && (
                          <div className="muted" style={{ marginTop: "0.25rem" }}>
                            {ev.page !== undefined && <span>Page {String(ev.page)}: </span>}
                            {ev.quote !== undefined && (
                              <span className="mono">{String(ev.quote)}</span>
                            )}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
