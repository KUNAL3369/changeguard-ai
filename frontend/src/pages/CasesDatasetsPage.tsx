import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import {
  ApiClientError,
  type CaseCreate,
  type CaseResult,
  type DatasetResult,
  type DocumentResult,
  type EvaluatorType,
  type PinnedCase,
  type ProjectResult,
  type Severity,
  type SpecBody,
} from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ProjectHeader } from "../components/ProjectHeader";
import { StatusBadge } from "../components/StatusBadge";

const INVOICE_FIELDS = [
  "invoice_number",
  "vendor_name",
  "invoice_date",
  "currency",
  "subtotal",
  "tax_amount",
  "total_amount",
] as const;

type FieldMode = "value" | "null" | "absent";

interface ExpectedDraftEntry {
  mode: FieldMode;
  value: string;
}

type ExpectedDraft = Record<(typeof INVOICE_FIELDS)[number], ExpectedDraftEntry>;

const DEFAULT_FIELD_SPECS: Record<string, SpecBody> = {
  invoice_number: { evaluator: "exact", severity: "critical", required: true },
  vendor_name: {
    evaluator: "normalized_string",
    case_sensitive: false,
    severity: "high",
    required: true,
  },
  invoice_date: { evaluator: "date", severity: "high", required: true },
  currency: { evaluator: "exact", severity: "high", required: true },
  subtotal: { evaluator: "numeric", tolerance: "0.02", severity: "high", required: true },
  tax_amount: { evaluator: "numeric", tolerance: "0.02", severity: "high", required: false },
  total_amount: { evaluator: "numeric", tolerance: "0.02", severity: "critical", required: true },
};

function makeEmptyExpectedDraft(): ExpectedDraft {
  return {
    invoice_number: { mode: "value", value: "" },
    vendor_name: { mode: "value", value: "" },
    invoice_date: { mode: "value", value: "" },
    currency: { mode: "value", value: "USD" },
    subtotal: { mode: "value", value: "" },
    tax_amount: { mode: "null", value: "" },
    total_amount: { mode: "value", value: "" },
  };
}

function draftFromExpectedJson(expected: Record<string, unknown>): ExpectedDraft {
  const draft = makeEmptyExpectedDraft();
  for (const field of INVOICE_FIELDS) {
    if (!(field in expected)) {
      draft[field] = { mode: "absent", value: "" };
    } else if (expected[field] === null) {
      draft[field] = { mode: "null", value: "" };
    } else {
      draft[field] = { mode: "value", value: String(expected[field]) };
    }
  }
  return draft;
}

function buildExpectedPayload(draft: ExpectedDraft): CaseCreate["expected"] {
  const out: Record<string, unknown> = {};
  for (const field of INVOICE_FIELDS) {
    const entry = draft[field];
    if (entry.mode === "absent") continue;
    out[field] = entry.mode === "null" ? null : entry.value;
  }
  return out as CaseCreate["expected"];
}

const TOLERANCE_RE = /^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$/;

export function CasesDatasetsPage() {
  const { projectId = "" } = useParams();
  const { api } = useAuth();

  const [project, setProject] = useState<ProjectResult | null>(null);
  const [docs, setDocs] = useState<DocumentResult[]>([]);
  const [cases, setCases] = useState<CaseResult[]>([]);
  const [datasets, setDatasets] = useState<DatasetResult[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Create case state
  const [caseName, setCaseName] = useState("");
  const [caseDocId, setCaseDocId] = useState("");
  const [caseTags, setCaseTags] = useState("normal");
  const [createExpected, setCreateExpected] = useState<ExpectedDraft>(makeEmptyExpectedDraft);
  const [caseErr, setCaseErr] = useState<string | null>(null);
  const [savingCase, setSavingCase] = useState(false);

  // Edit case / append expected state
  const [editingCase, setEditingCase] = useState<CaseResult | null>(null);
  const [editDraft, setEditDraft] = useState<ExpectedDraft>(makeEmptyExpectedDraft);
  const [editMsg, setEditMsg] = useState<string | null>(null);

  // Dataset create state
  const [dsName, setDsName] = useState("");
  const [dsDesc, setDsDesc] = useState("");
  const [selectedCaseIds, setSelectedCaseIds] = useState<string[]>([]);
  const [specs, setSpecs] = useState<Record<string, SpecBody>>(DEFAULT_FIELD_SPECS);
  const [dsErr, setDsErr] = useState<string | null>(null);
  const [creatingDs, setCreatingDs] = useState(false);

  // Selected dataset detail
  const [activeDataset, setActiveDataset] = useState<DatasetResult | null>(null);
  const [pinnedCases, setPinnedCases] = useState<PinnedCase[]>([]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [proj, docPage, casePage, dsPage] = await Promise.all([
        api.getProject(projectId),
        api.listDocuments(projectId, { limit: 100 }),
        api.listTestCases(projectId, { limit: 100 }),
        api.listDatasets(projectId, { limit: 100 }),
      ]);
      setProject(proj);
      setDocs(docPage.items);
      if (docPage.items[0]) {
        const firstId = docPage.items[0].id;
        setCaseDocId((prev) => prev || firstId);
      }
      setCases(casePage.items);
      setDatasets(dsPage.items);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to load cases and datasets");
    } finally {
      setLoading(false);
    }
  }, [api, projectId]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const handleCreateCase = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at) return;
    setCaseErr(null);
    setSavingCase(true);
    try {
      await api.createTestCase(project.id, {
        name: caseName.trim(),
        document_id: caseDocId,
        tags: caseTags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        expected: buildExpectedPayload(createExpected),
      });
      setCaseName("");
      setCreateExpected(makeEmptyExpectedDraft());
      await loadAll();
    } catch (err) {
      setCaseErr(err instanceof ApiClientError ? err.message : "Failed to create test case");
    } finally {
      setSavingCase(false);
    }
  };

  const handleSaveExpectedVersion = async (e: FormEvent) => {
    e.preventDefault();
    if (!editingCase || !project || project.archived_at) return;
    setCaseErr(null);
    setEditMsg(null);
    try {
      const updated = await api.replaceExpected(editingCase.id, {
        expected: buildExpectedPayload(editDraft),
      });
      setEditMsg(
        `Appended expected output v${updated.version}. Existing dataset pins remain unchanged.`
      );
      setEditingCase(null);
      await loadAll();
    } catch (err) {
      setCaseErr(err instanceof ApiClientError ? err.message : "Failed to append expected output");
    }
  };

  const handleCreateDataset = async (e: FormEvent) => {
    e.preventDefault();
    if (!project || project.archived_at) return;
    setDsErr(null);
    if (selectedCaseIds.length === 0) {
      setDsErr("Select at least one test case to pin.");
      return;
    }
    for (const [field, spec] of Object.entries(specs)) {
      if (spec.evaluator === "numeric") {
        const tol = spec.tolerance ?? "0";
        if (!TOLERANCE_RE.test(tol)) {
          setDsErr(`Numeric tolerance for "${field}" must be a non-negative decimal string.`);
          return;
        }
      }
    }
    setCreatingDs(true);
    try {
      await api.createDataset(project.id, {
        name: dsName.trim(),
        description: dsDesc.trim() || null,
        test_case_ids: selectedCaseIds,
        field_specs: specs,
      });
      setDsName("");
      setDsDesc("");
      setSelectedCaseIds([]);
      await loadAll();
    } catch (err) {
      setDsErr(err instanceof ApiClientError ? err.message : "Failed to create dataset version");
    } finally {
      setCreatingDs(false);
    }
  };

  const handleInspectDataset = async (ds: DatasetResult) => {
    setActiveDataset(ds);
    try {
      const pins = await api.getDatasetCases(ds.id);
      setPinnedCases(pins);
    } catch (err) {
      setDsErr(err instanceof ApiClientError ? err.message : "Failed to load pinned cases");
    }
  };

  if (loading) return <p role="status">Loading cases and datasets...</p>;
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
        Editing a test case&apos;s expected values appends a new expected-output version. Existing
        dataset versions remain immutable and keep their original pinned expected outputs.
      </div>

      {editMsg && (
        <div className="alert alert-info" role="status">
          {editMsg}
        </div>
      )}
      {caseErr && (
        <div className="alert alert-error" role="alert">
          {caseErr}
        </div>
      )}

      <div className="grid-2">
        <div className="card">
          <h2>Create test case</h2>
          <form onSubmit={handleCreateCase}>
            <div className="field">
              <label htmlFor="case-name">Case name</label>
              <input
                id="case-name"
                required
                disabled={isArchived || savingCase}
                value={caseName}
                onChange={(e) => setCaseName(e.target.value)}
                placeholder="inv-001"
              />
            </div>
            <div className="field">
              <label htmlFor="case-doc">PDF document</label>
              <select
                id="case-doc"
                disabled={isArchived || savingCase || docs.length === 0}
                value={caseDocId}
                onChange={(e) => setCaseDocId(e.target.value)}
              >
                {docs.map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.original_filename} ({d.page_count}p)
                  </option>
                ))}
              </select>
            </div>
            <div className="field">
              <label htmlFor="case-tags">Tags (comma-separated)</label>
              <input
                id="case-tags"
                disabled={isArchived || savingCase}
                value={caseTags}
                onChange={(e) => setCaseTags(e.target.value)}
              />
            </div>

            <h3>Expected invoice fields (strings preserve exact decimals)</h3>
            {INVOICE_FIELDS.map((field) => (
              <div
                key={field}
                style={{
                  display: "grid",
                  gridTemplateColumns: "130px 100px 1fr",
                  gap: "0.4rem",
                  marginBottom: "0.4rem",
                  alignItems: "center",
                }}
              >
                <label htmlFor={`create-${field}`} className="mono">
                  {field}
                </label>
                <select
                  aria-label={`${field} state`}
                  disabled={isArchived || savingCase}
                  value={createExpected[field].mode}
                  onChange={(e) =>
                    setCreateExpected((prev) => ({
                      ...prev,
                      [field]: { ...prev[field], mode: e.target.value as FieldMode },
                    }))
                  }
                >
                  <option value="value">value</option>
                  <option value="null">null</option>
                  <option value="absent">absent</option>
                </select>
                <input
                  id={`create-${field}`}
                  disabled={isArchived || savingCase || createExpected[field].mode !== "value"}
                  value={createExpected[field].value}
                  onChange={(e) =>
                    setCreateExpected((prev) => ({
                      ...prev,
                      [field]: { ...prev[field], value: e.target.value },
                    }))
                  }
                  placeholder={createExpected[field].mode === "value" ? "string value" : `(${createExpected[field].mode})`}
                />
              </div>
            ))}

            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || savingCase || !caseName.trim() || !caseDocId}
            >
              {savingCase ? "Saving..." : "Create test case"}
            </button>
          </form>
        </div>

        <div className="card">
          <h2>Test cases ({cases.length})</h2>
          {cases.length === 0 ? (
            <p className="muted">No test cases yet. Upload a PDF first, then create a case.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Select</th>
                    <th>Name</th>
                    <th>Expected ver</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {cases.map((c) => {
                    const checked = selectedCaseIds.includes(c.id);
                    return (
                      <tr key={c.id}>
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`Select ${c.name}`}
                            checked={checked}
                            onChange={(e) =>
                              setSelectedCaseIds((prev) =>
                                e.target.checked
                                  ? [...prev, c.id]
                                  : prev.filter((id) => id !== c.id)
                              )
                            }
                          />
                        </td>
                        <td>
                          <strong>{c.name}</strong>
                          <div className="muted">{c.tags.join(", ")}</div>
                        </td>
                        <td>v{c.current_expected.version}</td>
                        <td>
                          <button
                            type="button"
                            className="btn"
                            disabled={isArchived}
                            onClick={() => {
                              setEditingCase(c);
                              setEditDraft(draftFromExpectedJson(c.current_expected.expected_json));
                            }}
                          >
                            Edit expected
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {editingCase && (
            <form onSubmit={handleSaveExpectedVersion} style={{ marginTop: "1rem" }}>
              <h3>
                Append expected version for {editingCase.name} (current: v
                {editingCase.current_expected.version})
              </h3>
              {INVOICE_FIELDS.map((field) => (
                <div
                  key={field}
                  style={{
                    display: "grid",
                    gridTemplateColumns: "130px 100px 1fr",
                    gap: "0.4rem",
                    marginBottom: "0.4rem",
                    alignItems: "center",
                  }}
                >
                  <label htmlFor={`edit-${field}`} className="mono">
                    {field}
                  </label>
                  <select
                    aria-label={`Edit ${field} state`}
                    value={editDraft[field].mode}
                    onChange={(e) =>
                      setEditDraft((prev) => ({
                        ...prev,
                        [field]: { ...prev[field], mode: e.target.value as FieldMode },
                      }))
                    }
                  >
                    <option value="value">value</option>
                    <option value="null">null</option>
                    <option value="absent">absent</option>
                  </select>
                  <input
                    id={`edit-${field}`}
                    disabled={editDraft[field].mode !== "value"}
                    value={editDraft[field].value}
                    onChange={(e) =>
                      setEditDraft((prev) => ({
                        ...prev,
                        [field]: { ...prev[field], value: e.target.value },
                      }))
                    }
                  />
                </div>
              ))}
              <div style={{ display: "flex", gap: "0.5rem" }}>
                <button type="submit" className="btn btn-primary">
                  Save new expected version
                </button>
                <button type="button" className="btn" onClick={() => setEditingCase(null)}>
                  Cancel
                </button>
              </div>
            </form>
          )}
        </div>
      </div>

      <div className="grid-2">
        <div className="card">
          <h2>Create immutable dataset version</h2>
          {dsErr && (
            <div className="alert alert-error" role="alert">
              {dsErr}
            </div>
          )}
          <form onSubmit={handleCreateDataset}>
            <div className="field">
              <label htmlFor="ds-name">Dataset name</label>
              <input
                id="ds-name"
                required
                disabled={isArchived || creatingDs}
                value={dsName}
                onChange={(e) => setDsName(e.target.value)}
                placeholder="baseline-25"
              />
            </div>
            <div className="field">
              <label htmlFor="ds-desc">Description (optional)</label>
              <input
                id="ds-desc"
                disabled={isArchived || creatingDs}
                value={dsDesc}
                onChange={(e) => setDsDesc(e.target.value)}
              />
            </div>
            <p className="muted">Selected cases: {selectedCaseIds.length}</p>

            <h3>Field specs</h3>
            {Object.entries(specs).map(([field, spec]) => (
              <div
                key={field}
                style={{
                  display: "grid",
                  gridTemplateColumns: "120px 1fr 100px 90px",
                  gap: "0.35rem",
                  marginBottom: "0.4rem",
                  alignItems: "center",
                }}
              >
                <span className="mono">{field}</span>
                <select
                  aria-label={`${field} evaluator`}
                  disabled={isArchived || creatingDs}
                  value={spec.evaluator}
                  onChange={(e) =>
                    setSpecs((prev) => ({
                      ...prev,
                      [field]: { ...spec, evaluator: e.target.value as EvaluatorType },
                    }))
                  }
                >
                  <option value="exact">exact</option>
                  <option value="normalized_string">normalized_string</option>
                  <option value="numeric">numeric</option>
                  <option value="date">date</option>
                </select>
                <select
                  aria-label={`${field} severity`}
                  disabled={isArchived || creatingDs}
                  value={spec.severity ?? "critical"}
                  onChange={(e) =>
                    setSpecs((prev) => ({
                      ...prev,
                      [field]: { ...spec, severity: e.target.value as Severity },
                    }))
                  }
                >
                  <option value="critical">critical</option>
                  <option value="high">high</option>
                  <option value="medium">medium</option>
                  <option value="low">low</option>
                </select>
                <input
                  aria-label={`${field} tolerance`}
                  disabled={isArchived || creatingDs || spec.evaluator !== "numeric"}
                  value={spec.tolerance ?? ""}
                  onChange={(e) =>
                    setSpecs((prev) => ({
                      ...prev,
                      [field]: { ...spec, tolerance: e.target.value },
                    }))
                  }
                  placeholder={spec.evaluator === "numeric" ? "0.02" : "—"}
                />
              </div>
            ))}

            <button
              type="submit"
              className="btn btn-primary"
              disabled={isArchived || creatingDs || !dsName.trim()}
            >
              {creatingDs ? "Pinning..." : "Create dataset version"}
            </button>
          </form>
        </div>

        <div className="card">
          <h2>Dataset versions ({datasets.length})</h2>
          {datasets.length === 0 ? (
            <p className="muted">No immutable dataset versions yet.</p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Cases</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {datasets.map((ds) => (
                    <tr key={ds.id}>
                      <td>
                        <strong>
                          {ds.name} (v{ds.version_number})
                        </strong>{" "}
                        <StatusBadge value="BASELINE" />
                      </td>
                      <td>{ds.case_count}</td>
                      <td>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => void handleInspectDataset(ds)}
                        >
                          Inspect pins
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {activeDataset && (
            <div style={{ marginTop: "1rem" }}>
              <h3>
                Pinned snapshot: {activeDataset.name} (v{activeDataset.version_number}) — Read-only
              </h3>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Case</th>
                      <th>Expected ID</th>
                      <th>Pinned Expected JSON</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pinnedCases.map((pin) => (
                      <tr key={pin.test_case_id}>
                        <td>{pin.name}</td>
                        <td className="mono">{pin.expected_output_id.slice(0, 8)}…</td>
                        <td className="mono">{JSON.stringify(pin.expected_json)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
