import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import {
  ApiClientError,
  type EvaluationRunResult,
  type ProjectResult,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ProjectHeader } from "../components/ProjectHeader";
import { StatusBadge } from "../components/StatusBadge";

const COMPARABLE = new Set(["COMPLETED", "PARTIAL"]);

export function ProjectComparisonsPage() {
  const { projectId = "" } = useParams();
  const navigate = useNavigate();
  const { api } = useAuth();

  const [project, setProject] = useState<ProjectResult | null>(null);
  const [runs, setRuns] = useState<EvaluationRunResult[]>([]);
  const [baselineRunId, setBaselineRunId] = useState("");
  const [candidateRunId, setCandidateRunId] = useState("");
  const [existingCompId, setExistingCompId] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [proj, runPage] = await Promise.all([
        api.getProject(projectId),
        api.listEvaluationRuns(projectId, { limit: 100 }),
      ]);
      setProject(proj);
      const comparable = runPage.items.filter((r) => COMPARABLE.has(r.status));
      setRuns(comparable);
      if (comparable[1]) {
        setBaselineRunId((prev) => prev || comparable[1]!.id);
      }
      if (comparable[0]) {
        setCandidateRunId((prev) => prev || comparable[0]!.id);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load runs");
    } finally {
      setLoading(false);
    }
  }, [api, projectId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateComparison = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at) return;
    setError(null);
    if (!baselineRunId || !candidateRunId) {
      setError("Select both baseline and candidate runs.");
      return;
    }
    if (baselineRunId === candidateRunId) {
      setError("Baseline and candidate runs must be distinct.");
      return;
    }
    setSubmitting(true);
    try {
      const comp = await api.createComparison(project.id, {
        baseline_run_id: baselineRunId,
        candidate_run_id: candidateRunId,
      });
      navigate(`/comparisons/${comp.id}`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to create comparison");
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) return <p role="status">Loading comparable runs...</p>;
  if (!project) {
    return (
      <div className="alert alert-error" role="alert">
        {error ?? "Project not found"}
      </div>
    );
  }

  const isArchived = project.archived_at !== null;

  return (
    <div>
      <ProjectHeader project={project} />

      {error && (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <h2>Compare baseline vs candidate run</h2>
          <p className="muted">
            Select two COMPLETED or PARTIAL runs on the exact same immutable dataset version.
          </p>
          <form onSubmit={handleCreateComparison}>
            <div className="field">
              <label htmlFor="comp-baseline-run">Baseline run</label>
              <select
                id="comp-baseline-run"
                disabled={isArchived || submitting || runs.length === 0}
                value={baselineRunId}
                onChange={(e) => setBaselineRunId(e.target.value)}
              >
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.id.slice(0, 8)}… ({r.status}, ds {r.dataset_version_id.slice(0, 8)}…)
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="comp-candidate-run">Candidate run</label>
              <select
                id="comp-candidate-run"
                disabled={isArchived || submitting || runs.length === 0}
                value={candidateRunId}
                onChange={(e) => setCandidateRunId(e.target.value)}
              >
                {runs.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.id.slice(0, 8)}… ({r.status}, ds {r.dataset_version_id.slice(0, 8)}…)
                  </option>
                ))}
              </select>
            </div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || submitting || runs.length < 2}
            >
              {submitting ? "Comparing..." : "Compare runs"}
            </button>
          </form>
        </div>

        <div className="card">
          <h2>Open existing comparison</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              if (existingCompId.trim()) {
                navigate(`/comparisons/${existingCompId.trim()}`);
              }
            }}
          >
            <div className="field">
              <label htmlFor="open-comp-id">Comparison UUID</label>
              <input
                id="open-comp-id"
                value={existingCompId}
                onChange={(e) => setExistingCompId(e.target.value)}
                placeholder="UUID"
              />
            </div>
            <button type="submit" className="btn" disabled={!existingCompId.trim()}>
              Open comparison
            </button>
          </form>

          {runs.length > 0 && (
            <div style={{ marginTop: "1rem" }}>
              <h3>Comparable runs ({runs.length})</h3>
              <ul style={{ paddingLeft: "1.2rem" }}>
                {runs.slice(0, 6).map((r) => (
                  <li key={r.id} className="mono">
                    {r.id.slice(0, 8)}… <StatusBadge value={r.status} />
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
