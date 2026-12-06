import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ApiClientError,
  type ComparisonView,
  type OnFail,
  type ProjectResult,
  type ReleaseDecisionView,
  type ReleasePolicyView,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { StatusBadge } from "../components/StatusBadge";

function downloadTextBlob(filename: string, content: string, mimeType: string) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function ReleaseDecisionReportPage() {
  const { comparisonId = "" } = useParams();
  const { api } = useAuth();

  const [comparison, setComparison] = useState<ComparisonView | null>(null);
  const [project, setProject] = useState<ProjectResult | null>(null);
  const [policies, setPolicies] = useState<ReleasePolicyView[]>([]);
  const [selectedPolicyId, setSelectedPolicyId] = useState("");
  const [decision, setDecision] = useState<ReleaseDecisionView | null>(null);

  const [policyName, setPolicyName] = useState("mvp-release-gate");
  const [minPassRate, setMinPassRate] = useState("0.90");
  const [highOnFail, setHighOnFail] = useState<OnFail>("review");

  const [reportFormat, setReportFormat] = useState<"md" | "json">("md");
  const [reportMd, setReportMd] = useState<string | null>(null);
  const [reportJson, setReportJson] = useState<Record<string, unknown> | null>(null);
  const [reportNotice, setReportNotice] = useState<string | null>(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [actionErr, setActionErr] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const comp = await api.getComparison(comparisonId);
      setComparison(comp);
      const [proj, polPage] = await Promise.all([
        api.getProject(comp.project_id),
        api.listReleasePolicies(comp.project_id, { limit: 50 }),
      ]);
      setProject(proj);
      setPolicies(polPage.items);
      if (polPage.items[0]) {
        const firstId = polPage.items[0].id;
        setSelectedPolicyId((prev) => prev || firstId);
      }
      try {
        const dec = await api.getReleaseDecision(comparisonId);
        setDecision(dec);
      } catch (err) {
        if (!(err instanceof ApiClientError && err.status === 404)) {
          throw err;
        }
        setDecision(null);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load release decision");
    } finally {
      setLoading(false);
    }
  }, [api, comparisonId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreatePolicy = async (e: FormEvent) => {
    e.preventDefault();
    if (!comparison || project?.archived_at) return;
    setActionErr(null);
    try {
      const created = await api.createReleasePolicy(comparison.project_id, {
        name: policyName.trim(),
        rules: [
          { type: "no_critical_regression", on_fail: "fail" },
          { type: "no_high_regression", on_fail: highOnFail },
          { type: "min_pass_rate", value: minPassRate.trim(), on_fail: "fail" },
        ],
        enabled: true,
      });
      setSelectedPolicyId(created.id);
      await loadAll();
    } catch (err) {
      setActionErr(err instanceof ApiClientError ? err.message : "Failed to create policy");
    }
  };

  const handleApplyDecision = async () => {
    if (!comparison || !selectedPolicyId || project?.archived_at) return;
    setActionErr(null);
    try {
      const dec = await api.applyReleaseDecision(comparison.id, { policy_id: selectedPolicyId });
      setDecision(dec);
    } catch (err) {
      setActionErr(err instanceof ApiClientError ? err.message : "Failed to apply decision");
    }
  };

  const handleLoadReport = async (fmt: "md" | "json") => {
    if (!comparison) return;
    setReportFormat(fmt);
    setReportNotice(null);
    setActionErr(null);
    try {
      if (fmt === "md") {
        const md = await api.getComparisonReportMarkdown(comparison.id);
        setReportMd(md);
        setReportJson(null);
      } else {
        const js = await api.getComparisonReportJson(comparison.id);
        setReportJson(js);
        setReportMd(null);
      }
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 409) {
        setReportNotice("Apply a release policy decision first before generating the report.");
      } else {
        setActionErr(err instanceof ApiClientError ? err.message : "Failed to load report");
      }
    }
  };

  if (loading) return <p role="status">Loading release decision and report...</p>;
  if (error || !comparison) {
    return (
      <div className="alert alert-error" role="alert">
        {error ?? "Comparison not found"}
      </div>
    );
  }

  const isArchived = project?.archived_at !== null;

  return (
    <div>
      <div className="card">
        <p className="muted" style={{ margin: 0 }}>
          <Link to={`/comparisons/${comparison.id}`}>Back to comparison</Link>
        </p>
        <h1 style={{ margin: "0.25rem 0" }}>
          Release Decision &amp; Report{" "}
          {decision && <StatusBadge value={decision.decision} />}
        </h1>
        <div className="alert alert-info" role="note" style={{ marginTop: "0.75rem", marginBottom: 0 }}>
          Synthetic replay notice: `v1`/`v2`/`v3` replay workflows evaluate deterministic recorded
          fixtures for regression testing, not live LLM model accuracy.
        </div>
      </div>

      {actionErr && (
        <div className="alert alert-error" role="alert">
          {actionErr}
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <h2>Create release policy</h2>
          <form onSubmit={handleCreatePolicy}>
            <div className="field">
              <label htmlFor="pol-name">Policy name</label>
              <input
                id="pol-name"
                required
                disabled={isArchived}
                value={policyName}
                onChange={(e) => setPolicyName(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pol-pass-rate">Minimum pass rate (Decimal 0..1)</label>
              <input
                id="pol-pass-rate"
                required
                disabled={isArchived}
                value={minPassRate}
                onChange={(e) => setMinPassRate(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="pol-high-fail">On high regression</label>
              <select
                id="pol-high-fail"
                disabled={isArchived}
                value={highOnFail}
                onChange={(e) => setHighOnFail(e.target.value as OnFail)}
              >
                <option value="review">review (REVIEW_REQUIRED)</option>
                <option value="fail">fail (FAIL)</option>
              </select>
            </div>
            <button type="submit" className="btn btn-primary" disabled={isArchived}>
              Create policy
            </button>
          </form>
        </div>

        <div className="card">
          <h2>Authoritative release decision</h2>
          {decision ? (
            <div>
              <p>
                Decision: <StatusBadge value={decision.decision} />
              </p>
              <p className="muted mono">Policy ID: {decision.policy_id}</p>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Rule</th>
                      <th>Result</th>
                      <th>Observed</th>
                      <th>Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {decision.reasons.map((r, idx) => (
                      <tr key={idx}>
                        <td className="mono">{String(r.name ?? "")}</td>
                        <td>
                          <StatusBadge value={r.passed ? "PASS" : "FAIL"} />
                        </td>
                        <td className="mono">{String(r.observed ?? "")}</td>
                        <td>{String(r.message ?? "")}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ) : (
            <div>
              <p className="muted">No authoritative release decision recorded yet.</p>
              <div className="field">
                <label htmlFor="apply-policy-select">Select policy</label>
                <select
                  id="apply-policy-select"
                  disabled={isArchived || policies.length === 0}
                  value={selectedPolicyId}
                  onChange={(e) => setSelectedPolicyId(e.target.value)}
                >
                  {policies.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                disabled={isArchived || !selectedPolicyId}
                onClick={() => void handleApplyDecision()}
              >
                Apply release decision
              </button>
            </div>
          )}
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <h2 style={{ margin: 0 }}>Comparison Report</h2>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <button
              type="button"
              className={`btn ${reportFormat === "md" ? "btn-primary" : ""}`}
              onClick={() => void handleLoadReport("md")}
            >
              Load Markdown Report
            </button>
            <button
              type="button"
              className={`btn ${reportFormat === "json" ? "btn-primary" : ""}`}
              onClick={() => void handleLoadReport("json")}
            >
              Load JSON Report
            </button>
            {reportMd !== null && (
              <button
                type="button"
                className="btn"
                onClick={() =>
                  downloadTextBlob(
                    `comparison-${comparison.id}.md`,
                    reportMd,
                    "text/markdown;charset=utf-8"
                  )
                }
              >
                Download .md
              </button>
            )}
            {reportJson !== null && (
              <button
                type="button"
                className="btn"
                onClick={() =>
                  downloadTextBlob(
                    `comparison-${comparison.id}.json`,
                    JSON.stringify(reportJson, null, 2),
                    "application/json;charset=utf-8"
                  )
                }
              >
                Download .json
              </button>
            )}
          </div>
        </div>

        {reportNotice && (
          <div className="alert alert-warn" role="status">
            {reportNotice}
          </div>
        )}

        {reportMd !== null && (
          <pre
            className="mono"
            style={{
              whiteSpace: "pre-wrap",
              background: "var(--bg-subtle)",
              padding: "1rem",
              borderRadius: "var(--radius-sm)",
            }}
          >
            {reportMd}
          </pre>
        )}

        {reportJson !== null && (
          <pre
            className="mono"
            style={{
              whiteSpace: "pre-wrap",
              background: "var(--bg-subtle)",
              padding: "1rem",
              borderRadius: "var(--radius-sm)",
            }}
          >
            {JSON.stringify(reportJson, null, 2)}
          </pre>
        )}
      </div>
    </div>
  );
}
