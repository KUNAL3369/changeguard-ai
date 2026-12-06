import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import {
  ApiClientError,
  type CaseResultView,
  type DatasetResult,
  type EvaluationRunResult,
  type ProjectResult,
  type WorkflowVersionCreate,
  type WorkflowVersionResult,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ProjectHeader } from "../components/ProjectHeader";
import { StatusBadge } from "../components/StatusBadge";

const DEFAULT_SCHEMA = JSON.stringify(
  {
    type: "object",
    properties: { fields: { type: "object" } },
    required: ["fields"],
  },
  null,
  2
);

const TERMINAL_RUN_STATUSES = new Set(["COMPLETED", "PARTIAL", "FAILED", "CANCELLED"]);

export function WorkflowsRunsPage() {
  const { projectId = "" } = useParams();
  const { api } = useAuth();

  const [project, setProject] = useState<ProjectResult | null>(null);
  const [workflows, setWorkflows] = useState<WorkflowVersionResult[]>([]);
  const [datasets, setDatasets] = useState<DatasetResult[]>([]);
  const [runs, setRuns] = useState<EvaluationRunResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Workflow form
  const [wfName, setWfName] = useState("");
  const [provider, setProvider] = useState("replay");
  const [modelId, setModelId] = useState("replay-v1");
  const [promptTemplate, setPromptTemplate] = useState(
    "Extract the 7 invoice fields and return JSON with evidence."
  );
  const [schemaText, setSchemaText] = useState(DEFAULT_SCHEMA);
  const [recordingPath, setRecordingPath] = useState("sample_data/recordings/v1.json");
  const [wfErr, setWfErr] = useState<string | null>(null);
  const [creatingWf, setCreatingWf] = useState(false);

  // Run submission
  const [runDatasetId, setRunDatasetId] = useState("");
  const [runWorkflowId, setRunWorkflowId] = useState("");
  const [runErr, setRunErr] = useState<string | null>(null);
  const [startingRun, setStartingRun] = useState(false);

  // Active polling & results inspection
  const [pollingRunId, setPollingRunId] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const [inspectedRun, setInspectedRun] = useState<EvaluationRunResult | null>(null);
  const [caseResults, setCaseResults] = useState<CaseResultView[]>([]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [proj, wfPage, dsPage, runPage] = await Promise.all([
        api.getProject(projectId),
        api.listWorkflowVersions(projectId, { limit: 100 }),
        api.listDatasets(projectId, { limit: 100 }),
        api.listEvaluationRuns(projectId, { limit: 50 }),
      ]);
      setProject(proj);
      setWorkflows(wfPage.items);
      setDatasets(dsPage.items);
      setRuns(runPage.items);
      if (dsPage.items[0]) {
        const firstDs = dsPage.items[0].id;
        setRunDatasetId((prev) => prev || firstDs);
      }
      if (wfPage.items[0]) {
        const firstWf = wfPage.items[0].id;
        setRunWorkflowId((prev) => prev || firstWf);
      }
      const activeRun = runPage.items.find((r) => !TERMINAL_RUN_STATUSES.has(r.status));
      if (activeRun) {
        setPollingRunId(activeRun.id);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load workflows and runs");
    } finally {
      setLoading(false);
    }
  }, [api, projectId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    if (!pollingRunId) return;
    let active = true;
    const controller = new AbortController();
    let pollCount = 0;
    let consecutiveFailures = 0;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const tick = async () => {
      if (!active || pollCount >= 300) return;
      pollCount += 1;
      try {
        const updated = await api.getEvaluationRun(pollingRunId, controller.signal);
        if (!active) return;
        consecutiveFailures = 0;
        setPollError(null);
        setRuns((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
        if (TERMINAL_RUN_STATUSES.has(updated.status)) {
          setPollingRunId(null);
          return;
        }
      } catch (err) {
        if (!active) return;
        if (err instanceof ApiClientError && err.code === "request_aborted") return;
        consecutiveFailures += 1;
        if (consecutiveFailures >= 3) {
          setPollError(
            err instanceof ApiClientError
              ? `Polling paused after repeated errors: ${err.message}`
              : "Polling paused due to network errors."
          );
          setPollingRunId(null);
          return;
        }
      }
      if (active) {
        timer = setTimeout(() => void tick(), 2000);
      }
    };

    timer = setTimeout(() => void tick(), 2000);
    return () => {
      active = false;
      controller.abort();
      if (timer) clearTimeout(timer);
    };
  }, [api, pollingRunId]);

  const handleCreateWorkflow = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at) return;
    setWfErr(null);

    let parsedSchema: Record<string, unknown>;
    try {
      const obj = JSON.parse(schemaText) as unknown;
      if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
        setWfErr("Extraction schema must be a JSON object.");
        return;
      }
      parsedSchema = obj as Record<string, unknown>;
    } catch {
      setWfErr("Extraction schema must be valid JSON.");
      return;
    }

    const config: WorkflowVersionCreate["config"] =
      provider === "replay" ? { recording: recordingPath.trim() } : { temperature: 0 };

    setCreatingWf(true);
    try {
      await api.createWorkflowVersion(project.id, {
        name: wfName.trim(),
        provider,
        model_identifier: modelId.trim(),
        prompt_template: promptTemplate,
        extraction_schema: parsedSchema as WorkflowVersionCreate["extraction_schema"],
        config,
      });
      setWfName("");
      await loadAll();
    } catch (err) {
      setWfErr(err instanceof ApiClientError ? err.message : "Failed to create workflow version");
    } finally {
      setCreatingWf(false);
    }
  };

  const handleMarkBaseline = async (workflowId: string) => {
    if (!project || project.archived_at) return;
    setWfErr(null);
    try {
      await api.markWorkflowBaseline(workflowId);
      await loadAll();
    } catch (err) {
      setWfErr(err instanceof ApiClientError ? err.message : "Failed to mark baseline");
    }
  };

  const handleStartRun = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at || !runDatasetId || !runWorkflowId) return;
    setRunErr(null);
    setStartingRun(true);
    try {
      const created = await api.createEvaluationRun(project.id, {
        dataset_version_id: runDatasetId,
        workflow_version_id: runWorkflowId,
      });
      setRuns((prev) => [created, ...prev]);
      setPollingRunId(created.id);
    } catch (err) {
      setRunErr(err instanceof ApiClientError ? err.message : "Failed to start evaluation run");
    } finally {
      setStartingRun(false);
    }
  };

  const handleInspectRun = async (run: EvaluationRunResult) => {
    setInspectedRun(run);
    setRunErr(null);
    try {
      const page = await api.listRunResults(run.id, { limit: 100 });
      setCaseResults(page.items);
    } catch (err) {
      setRunErr(err instanceof ApiClientError ? err.message : "Failed to load run results");
    }
  };

  if (loading) return <p role="status">Loading workflows and runs...</p>;
  if (error || !project) {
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

      <div className="alert alert-info" role="note">
        Workflow versions are immutable once created. Provider API keys live server-side and are
        never collected or stored in the browser.
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Register workflow version</h2>
          {wfErr && (
            <div className="alert alert-error" role="alert">
              {wfErr}
            </div>
          )}
          <form onSubmit={handleCreateWorkflow}>
            <div className="field">
              <label htmlFor="wf-name">Workflow name</label>
              <input
                id="wf-name"
                required
                disabled={isArchived || creatingWf}
                value={wfName}
                onChange={(e) => setWfName(e.target.value)}
                placeholder="Replay v1"
              />
            </div>
            <div className="field">
              <label htmlFor="wf-provider">Provider</label>
              <select
                id="wf-provider"
                disabled={isArchived || creatingWf}
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
              >
                <option value="replay">replay (deterministic fixture)</option>
                <option value="mock">mock (deterministic)</option>
                <option value="gemini">gemini (server-side key)</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="wf-model">Model identifier</label>
              <input
                id="wf-model"
                required
                disabled={isArchived || creatingWf}
                value={modelId}
                onChange={(e) => setModelId(e.target.value)}
              />
            </div>
            {provider === "replay" && (
              <div className="field">
                <label htmlFor="wf-recording">Replay recording path</label>
                <input
                  id="wf-recording"
                  required
                  disabled={isArchived || creatingWf}
                  value={recordingPath}
                  onChange={(e) => setRecordingPath(e.target.value)}
                />
              </div>
            )}
            <div className="field">
              <label htmlFor="wf-prompt">Prompt template</label>
              <textarea
                id="wf-prompt"
                rows={3}
                required
                disabled={isArchived || creatingWf}
                value={promptTemplate}
                onChange={(e) => setPromptTemplate(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="wf-schema">Extraction JSON Schema</label>
              <textarea
                id="wf-schema"
                className="mono"
                rows={4}
                required
                disabled={isArchived || creatingWf}
                value={schemaText}
                onChange={(e) => setSchemaText(e.target.value)}
              />
            </div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || creatingWf || !wfName.trim()}
            >
              {creatingWf ? "Creating..." : "Create workflow version"}
            </button>
          </form>
        </div>

        <div className="card">
          <h2>Workflow versions ({workflows.length})</h2>
          {workflows.length === 0 ? (
            <p className="muted">No workflow versions registered yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Provider / Model</th>
                    <th>Prompt Hash</th>
                    <th>Baseline</th>
                  </tr>
                </thead>
                <tbody>
                  {workflows.map((wf) => (
                    <tr key={wf.id}>
                      <td>
                        <strong>
                          {wf.name} (v{wf.version_number})
                        </strong>
                      </td>
                      <td>
                        {wf.provider} / <span className="mono">{wf.model_identifier}</span>
                      </td>
                      <td className="mono">{wf.prompt_hash.slice(0, 12)}…</td>
                      <td>
                        {wf.is_baseline ? (
                          <StatusBadge value="BASELINE" />
                        ) : (
                          <button
                            type="button"
                            className="btn"
                            disabled={isArchived}
                            onClick={() => void handleMarkBaseline(wf.id)}
                          >
                            Mark baseline
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <hr style={{ margin: "1.25rem 0", border: "none", borderTop: "1px solid var(--border-color)" }} />

          <h2>Start evaluation run</h2>
          {runErr && (
            <div className="alert alert-error" role="alert">
              {runErr}
            </div>
          )}
          <form onSubmit={handleStartRun}>
            <div className="field">
              <label htmlFor="run-dataset">Dataset version</label>
              <select
                id="run-dataset"
                disabled={isArchived || startingRun || datasets.length === 0}
                value={runDatasetId}
                onChange={(e) => setRunDatasetId(e.target.value)}
              >
                {datasets.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name} (v{d.version_number}, {d.case_count} cases)
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="run-workflow">Workflow version</label>
              <select
                id="run-workflow"
                disabled={isArchived || startingRun || workflows.length === 0}
                value={runWorkflowId}
                onChange={(e) => setRunWorkflowId(e.target.value)}
              >
                {workflows.map((w) => (
                  <option key={w.id} value={w.id}>
                    {w.name} (v{w.version_number})
                  </option>
                ))}
              </select>
            </div>
            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || startingRun || !runDatasetId || !runWorkflowId}
            >
              {startingRun ? "Submitting..." : "Start evaluation run"}
            </button>
          </form>
        </div>
      </div>

      <div className="card">
        <h2>Evaluation runs ({runs.length})</h2>
        {pollError && (
          <div className="alert alert-warn" role="alert">
            {pollError}
          </div>
        )}
        {runs.length === 0 ? (
          <p className="muted">No evaluation runs yet.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run ID</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Latency</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((r) => (
                  <tr key={r.id}>
                    <td className="mono">{r.id.slice(0, 8)}…</td>
                    <td>
                      <StatusBadge value={r.status} />
                    </td>
                    <td>
                      {r.completed_cases}/{r.total_cases} (errors: {r.failed_cases})
                    </td>
                    <td>{r.total_latency_ms ?? "—"} ms</td>
                    <td>
                      <button
                        type="button"
                        className="btn"
                        onClick={() => void handleInspectRun(r)}
                      >
                        Inspect results
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {inspectedRun && (
          <div style={{ marginTop: "1rem" }}>
            <h3>
              Run results: <span className="mono">{inspectedRun.id}</span>{" "}
              <StatusBadge value={inspectedRun.status} />
            </h3>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Case ID</th>
                    <th>Status</th>
                    <th>Attempts</th>
                    <th>Field Evaluations</th>
                    <th>Error</th>
                  </tr>
                </thead>
                <tbody>
                  {caseResults.map((cr) => (
                    <tr key={cr.id}>
                      <td className="mono">{cr.test_case_id.slice(0, 8)}…</td>
                      <td>
                        <StatusBadge value={cr.status} />
                      </td>
                      <td>{cr.attempts}</td>
                      <td>
                        {cr.field_evaluations.filter((f) => f.passed).length}/
                        {cr.field_evaluations.length} passed
                      </td>
                      <td className="muted">{cr.execution_error ?? "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
