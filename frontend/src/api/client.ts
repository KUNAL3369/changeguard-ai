import type { components } from "./schema";

export type Schemas = components["schemas"];
export type ProjectResult = Schemas["ProjectResult"];
export type ProjectCreate = Schemas["ProjectCreate"];
export type ProjectPatch = Schemas["ProjectPatch"];
export type PageProjectResult = Schemas["Page_ProjectResult_"];
export type DocumentResult = Schemas["DocumentResult"];
export type PageDocumentResult = Schemas["Page_DocumentResult_"];
export type CaseResult = Schemas["CaseResult"];
export type CaseCreate = Schemas["CaseCreate"];
export type CasePatch = Schemas["CasePatch"];
export type PageCaseResult = Schemas["Page_CaseResult_"];
export type ExpectedBody = Schemas["ExpectedBody"];
export type ExpectedResult = Schemas["ExpectedResult"];
export type DatasetCreate = Schemas["DatasetCreate"];
export type DatasetResult = Schemas["DatasetResult"];
export type PageDatasetResult = Schemas["Page_DatasetResult_"];
export type PinnedCase = Schemas["PinnedCase"];
export type SpecBody = Schemas["SpecBody"];
export type EvaluatorType = Schemas["EvaluatorType"];
export type Severity = Schemas["Severity"];
export type DateOrder = Schemas["DateOrder"];
export type WorkflowVersionCreate = Schemas["WorkflowVersionCreate"];
export type WorkflowVersionResult = Schemas["WorkflowVersionResult"];
export type PageWorkflowVersionResult = Schemas["Page_WorkflowVersionResult_"];
export type EvaluationRunCreate = Schemas["EvaluationRunCreate"];
export type EvaluationRunResult = Schemas["EvaluationRunResult"];
export type PageEvaluationRunResult = Schemas["Page_EvaluationRunResult_"];
export type CaseResultView = Schemas["CaseResultView"];
export type PageCaseResultView = Schemas["Page_CaseResultView_"];
export type FieldEvaluationView = Schemas["FieldEvaluationView"];
export type ComparisonCreate = Schemas["ComparisonCreate"];
export type ComparisonView = Schemas["ComparisonView"];
export type RegressionResultView = Schemas["RegressionResultView"];
export type PageRegressionResultView = Schemas["Page_RegressionResultView_"];
export type Classification = Schemas["Classification"];
export type ReleasePolicyCreate = Schemas["ReleasePolicyCreate"];
export type ReleasePolicyView = Schemas["ReleasePolicyView"];
export type PageReleasePolicyView = Schemas["Page_ReleasePolicyView_"];
export type ReleaseDecisionCreate = Schemas["ReleaseDecisionCreate"];
export type ReleaseDecisionView = Schemas["ReleaseDecisionView"];
export type PolicyRuleBody = Schemas["PolicyRuleBody"];
export type RuleType = Schemas["RuleType"];
export type OnFail = Schemas["OnFail"];

export interface DownloadUrlResult {
  url: string;
  expires_in: number;
}

const JWT_RE = /(Bearer\s+)[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+\.[A-Za-z0-9\-_]+/gi;
const PAT_RE = /(cg_pat_)[A-Za-z0-9_-]+/g;
const SIGNED_URL_RE = /(\/api\/v1\/documents\/[0-9a-f-]+\/content\?)[^\s]+/gi;

export function redactSecrets(text: string, token?: string | null): string {
  let cleaned = text;
  if (token) {
    cleaned = cleaned.split(token).join("***REDACTED***");
  }
  cleaned = cleaned.replace(JWT_RE, "$1***REDACTED***");
  cleaned = cleaned.replace(PAT_RE, "$1***REDACTED***");
  cleaned = cleaned.replace(SIGNED_URL_RE, "$1***REDACTED***");
  return cleaned;
}

export function resolveApiBaseUrl(rawUrl: string | undefined): string {
  const trimmed = (rawUrl ?? "").trim();
  if (!trimmed) {
    return "";
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    throw new Error("Invalid VITE_API_BASE_URL");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("VITE_API_BASE_URL must use http or https");
  }
  if (parsed.username || parsed.password || parsed.search || parsed.hash) {
    throw new Error("VITE_API_BASE_URL must not contain credentials, query, or fragment");
  }
  if (parsed.pathname !== "/" && parsed.pathname !== "") {
    throw new Error("VITE_API_BASE_URL must be an origin without a path");
  }
  return parsed.origin;
}

export function resolveTrustedDownloadUrl(rawUrl: string, apiBaseUrl: string): string {
  if (rawUrl.startsWith("/") && !rawUrl.startsWith("//")) {
    const origin = apiBaseUrl || (typeof window !== "undefined" ? window.location.origin : "");
    return `${origin}${rawUrl}`;
  }
  const parsed = new URL(rawUrl);
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    throw new Error("Unsupported download URL scheme");
  }
  return parsed.toString();
}

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: Record<string, unknown>;

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {}
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export interface ApiClientConfig {
  baseUrl?: string;
  getToken: () => string | null;
  onUnauthorized?: () => void;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

export class ChangeGuardApiClient {
  readonly baseUrl: string;
  private readonly getToken: () => string | null;
  private readonly onUnauthorized?: () => void;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(config: ApiClientConfig) {
    this.baseUrl = resolveApiBaseUrl(config.baseUrl ?? import.meta.env.VITE_API_BASE_URL);
    this.getToken = config.getToken;
    this.onUnauthorized = config.onUnauthorized;
    this.timeoutMs = config.timeoutMs ?? 30_000;
    this.fetchImpl = config.fetchImpl ?? ((...args) => fetch(...args));
  }

  private async request<T>(
    method: string,
    path: string,
    options: {
      body?: unknown;
      formData?: FormData;
      signal?: AbortSignal;
      expectText?: boolean;
      skipAuth?: boolean;
    } = {}
  ): Promise<T> {
    const token = options.skipAuth ? null : this.getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    let bodyInit: BodyInit | undefined;
    if (options.formData) {
      bodyInit = options.formData;
    } else if (options.body !== undefined) {
      headers["Content-Type"] = "application/json";
      bodyInit = JSON.stringify(options.body);
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    const onAbort = () => controller.abort();
    options.signal?.addEventListener("abort", onAbort, { once: true });

    let resp: Response;
    try {
      resp = await this.fetchImpl(`${this.baseUrl}${path}`, {
        method,
        headers,
        body: bodyInit,
        redirect: "manual",
        signal: controller.signal,
      });
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        throw new ApiClientError(0, "request_aborted", "Request timed out or was cancelled");
      }
      const msg = err instanceof Error ? redactSecrets(err.message, token) : "Network error";
      throw new ApiClientError(0, "network_error", `Network error: ${msg}`);
    } finally {
      clearTimeout(timer);
      options.signal?.removeEventListener("abort", onAbort);
    }

    if (resp.type === "opaqueredirect" || (resp.status >= 300 && resp.status < 400)) {
      throw new ApiClientError(
        resp.status || 302,
        "redirect_blocked",
        "Unexpected redirect blocked for credential safety"
      );
    }

    if (resp.status === 401) {
      this.onUnauthorized?.();
    }

    if (!resp.ok) {
      let code = `http_${resp.status}`;
      let message = `Request failed (${resp.status})`;
      let details: Record<string, unknown> = {};
      try {
        const payload = (await resp.json()) as Record<string, unknown>;
        const errObj = payload.error;
        if (errObj && typeof errObj === "object") {
          const e = errObj as Record<string, unknown>;
          if (typeof e.code === "string") code = e.code;
          if (typeof e.message === "string") message = redactSecrets(e.message, token);
          if (e.details && typeof e.details === "object") {
            details = e.details as Record<string, unknown>;
          }
        } else if (typeof payload.detail === "string") {
          message = redactSecrets(payload.detail, token);
        }
      } catch {
        // Ignore non-JSON error bodies
      }
      throw new ApiClientError(resp.status, code, message, details);
    }

    if (resp.status === 204) {
      return undefined as T;
    }
    if (options.expectText) {
      return (await resp.text()) as T;
    }
    return (await resp.json()) as T;
  }

  getHealth() {
    return this.request<{ status: string }>("GET", "/health", { skipAuth: true });
  }

  listProjects(params: { includeArchived?: boolean; limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.includeArchived) q.set("include_archived", "true");
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageProjectResult>("GET", `/api/v1/projects${qs ? `?${qs}` : ""}`);
  }

  createProject(body: ProjectCreate) {
    return this.request<ProjectResult>("POST", "/api/v1/projects", { body });
  }

  getProject(projectId: string) {
    return this.request<ProjectResult>("GET", `/api/v1/projects/${projectId}`);
  }

  updateProject(projectId: string, body: ProjectPatch) {
    return this.request<ProjectResult>("PATCH", `/api/v1/projects/${projectId}`, { body });
  }

  archiveProject(projectId: string) {
    return this.request<void>("DELETE", `/api/v1/projects/${projectId}`);
  }

  listDocuments(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageDocumentResult>(
      "GET",
      `/api/v1/projects/${projectId}/documents${qs ? `?${qs}` : ""}`
    );
  }

  uploadDocument(projectId: string, file: File) {
    const formData = new FormData();
    formData.append("file", file);
    return this.request<DocumentResult>("POST", `/api/v1/projects/${projectId}/documents`, {
      formData,
    });
  }

  getDocumentDownloadUrl(documentId: string) {
    return this.request<DownloadUrlResult>("GET", `/api/v1/documents/${documentId}/download`);
  }

  listTestCases(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageCaseResult>(
      "GET",
      `/api/v1/projects/${projectId}/test-cases${qs ? `?${qs}` : ""}`
    );
  }

  createTestCase(projectId: string, body: CaseCreate) {
    return this.request<CaseResult>("POST", `/api/v1/projects/${projectId}/test-cases`, { body });
  }

  updateTestCase(caseId: string, body: CasePatch) {
    return this.request<CaseResult>("PATCH", `/api/v1/test-cases/${caseId}`, { body });
  }

  replaceExpected(caseId: string, body: ExpectedBody) {
    return this.request<ExpectedResult>("PUT", `/api/v1/test-cases/${caseId}/expected`, { body });
  }

  listDatasets(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageDatasetResult>(
      "GET",
      `/api/v1/projects/${projectId}/datasets${qs ? `?${qs}` : ""}`
    );
  }

  createDataset(projectId: string, body: DatasetCreate) {
    return this.request<DatasetResult>("POST", `/api/v1/projects/${projectId}/datasets`, { body });
  }

  getDataset(datasetId: string) {
    return this.request<DatasetResult>("GET", `/api/v1/datasets/${datasetId}`);
  }

  getDatasetCases(datasetId: string) {
    return this.request<PinnedCase[]>("GET", `/api/v1/datasets/${datasetId}/cases`);
  }

  listWorkflowVersions(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageWorkflowVersionResult>(
      "GET",
      `/api/v1/projects/${projectId}/workflow-versions${qs ? `?${qs}` : ""}`
    );
  }

  createWorkflowVersion(projectId: string, body: WorkflowVersionCreate) {
    return this.request<WorkflowVersionResult>(
      "POST",
      `/api/v1/projects/${projectId}/workflow-versions`,
      { body }
    );
  }

  markWorkflowBaseline(workflowId: string) {
    return this.request<WorkflowVersionResult>(
      "POST",
      `/api/v1/workflow-versions/${workflowId}/mark-baseline`
    );
  }

  listEvaluationRuns(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageEvaluationRunResult>(
      "GET",
      `/api/v1/projects/${projectId}/evaluation-runs${qs ? `?${qs}` : ""}`
    );
  }

  createEvaluationRun(projectId: string, body: EvaluationRunCreate) {
    return this.request<EvaluationRunResult>(
      "POST",
      `/api/v1/projects/${projectId}/evaluation-runs`,
      { body }
    );
  }

  getEvaluationRun(runId: string, signal?: AbortSignal) {
    return this.request<EvaluationRunResult>("GET", `/api/v1/evaluation-runs/${runId}`, { signal });
  }

  listRunResults(runId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageCaseResultView>(
      "GET",
      `/api/v1/evaluation-runs/${runId}/results${qs ? `?${qs}` : ""}`
    );
  }

  createComparison(projectId: string, body: ComparisonCreate) {
    return this.request<ComparisonView>("POST", `/api/v1/projects/${projectId}/comparisons`, {
      body,
    });
  }

  getComparison(comparisonId: string) {
    return this.request<ComparisonView>("GET", `/api/v1/comparisons/${comparisonId}`);
  }

  listRegressions(
    comparisonId: string,
    params: {
      severity?: Severity;
      field?: string;
      classification?: Classification;
      test_case?: string;
      limit?: number;
      offset?: number;
    } = {}
  ) {
    const q = new URLSearchParams();
    if (params.severity) q.set("severity", params.severity);
    if (params.field) q.set("field", params.field);
    if (params.classification) q.set("classification", params.classification);
    if (params.test_case) q.set("test_case", params.test_case);
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageRegressionResultView>(
      "GET",
      `/api/v1/comparisons/${comparisonId}/regressions${qs ? `?${qs}` : ""}`
    );
  }

  listReleasePolicies(projectId: string, params: { limit?: number; offset?: number } = {}) {
    const q = new URLSearchParams();
    if (params.limit !== undefined) q.set("limit", String(params.limit));
    if (params.offset !== undefined) q.set("offset", String(params.offset));
    const qs = q.toString();
    return this.request<PageReleasePolicyView>(
      "GET",
      `/api/v1/projects/${projectId}/release-policies${qs ? `?${qs}` : ""}`
    );
  }

  createReleasePolicy(projectId: string, body: ReleasePolicyCreate) {
    return this.request<ReleasePolicyView>(
      "POST",
      `/api/v1/projects/${projectId}/release-policies`,
      { body }
    );
  }

  applyReleaseDecision(comparisonId: string, body: ReleaseDecisionCreate) {
    return this.request<ReleaseDecisionView>(
      "POST",
      `/api/v1/comparisons/${comparisonId}/release-decision`,
      { body }
    );
  }

  getReleaseDecision(comparisonId: string) {
    return this.request<ReleaseDecisionView>(
      "GET",
      `/api/v1/comparisons/${comparisonId}/release-decision`
    );
  }

  getComparisonReportJson(comparisonId: string) {
    return this.request<Record<string, unknown>>(
      "GET",
      `/api/v1/comparisons/${comparisonId}/report?format=json`
    );
  }

  getComparisonReportMarkdown(comparisonId: string) {
    return this.request<string>("GET", `/api/v1/comparisons/${comparisonId}/report?format=md`, {
      expectText: true,
    });
  }
}
