import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError, type ChangeGuardApiClient } from "../api/client";
import { AuthProvider, type AuthAdapter } from "../auth/AuthContext";
import { AppRoutes } from "../App";

const mockAuth: AuthAdapter = {
  isConfigured: true,
  async getSession() {
    return { accessToken: "jwt", user: { id: "u-1", email: "owner@example.com" } };
  },
  async signInWithPassword() {
    throw new Error("unused");
  },
  async signOut() {},
  onAuthStateChange() {
    return () => {};
  },
};

describe("T43 Failure inspection, evidence triad, decisions, and reports", () => {
  it("displays expected vs baseline vs candidate, VERIFIED/UNVERIFIED/NOT_PROVIDED evidence, and 300s PDF link", async () => {
    const api = {
      baseUrl: "https://api.example.com",
      getComparison: vi.fn().mockResolvedValue({
        id: "comp-1",
        project_id: "p-1",
        baseline_run_id: "r-base",
        candidate_run_id: "r-cand",
        dataset_version_id: "ds-1",
      }),
      listRegressions: vi.fn().mockResolvedValue({
        items: [
          {
            id: "reg-1",
            test_case_id: "c-1",
            field_path: "total_amount",
            classification: "REGRESSION",
            severity: "critical",
            explanation: "total_amount regressed",
            details: { expected: "1671.43", baseline_actual: "1671.43", candidate_actual: "999.00" },
          },
          {
            id: "reg-2",
            test_case_id: "c-1",
            field_path: "tax_amount",
            classification: "UNCHANGED_PASS",
            severity: "high",
            explanation: "tax_amount matched",
            details: { expected: null },
          },
        ],
        total: 2,
      }),
      listRunResults: vi
        .fn()
        .mockResolvedValueOnce({
          items: [
            {
              test_case_id: "c-1",
              execution_error: null,
              field_evaluations: [
                { field_path: "total_amount", actual_value: "1671.43", actual_state: "present" },
                { field_path: "tax_amount", actual_value: null, actual_state: "absent" },
              ],
            },
          ],
        })
        .mockResolvedValueOnce({
          items: [
            {
              test_case_id: "c-1",
              execution_error: null,
              field_evaluations: [
                {
                  field_path: "total_amount",
                  expected_value: "1671.43",
                  actual_value: "999.00",
                  actual_state: "present",
                  failure_reason: "tolerance_exceeded",
                  evidence: { page: 1, quote: "Amount Due: 999.00" },
                  evidence_verified: false,
                },
                {
                  field_path: "tax_amount",
                  expected_value: null,
                  actual_value: null,
                  actual_state: "null",
                  evidence: null,
                  evidence_verified: false,
                },
              ],
            },
          ],
        }),
      getDatasetCases: vi.fn().mockResolvedValue([
        { test_case_id: "c-1", document_id: "doc-1", name: "inv-004", expected_output_id: "e-1", expected_json: {} },
      ]),
      getDocumentDownloadUrl: vi.fn().mockResolvedValue({
        url: "/api/v1/documents/doc-1/content?exp=1&sig=xyz",
        expires_in: 300,
      }),
    } as unknown as ChangeGuardApiClient;

    render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/comparisons/comp-1/cases/c-1?field=total_amount"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText("Amount Due: 999.00")).toBeInTheDocument();
    expect(screen.getByText("UNVERIFIED")).toBeInTheDocument();
    expect(screen.getByText("NOT_PROVIDED")).toBeInTheDocument();
    expect(screen.getByText("(absent)")).toBeInTheDocument();
    expect(screen.getAllByText("(null)").length).toBeGreaterThanOrEqual(1);

    await userEvent.click(screen.getByRole("button", { name: "Open source PDF" }));
    expect(await screen.findByRole("link", { name: "View Invoice PDF" })).toHaveAttribute(
      "href",
      "https://api.example.com/api/v1/documents/doc-1/content?exp=1&sig=xyz"
    );
  });

  it("handles 409 decision_required, applies decision, and renders Markdown as escaped text", async () => {
    const applyReleaseDecision = vi.fn().mockResolvedValue({
      id: "dec-1",
      comparison_id: "comp-1",
      policy_id: "pol-1",
      decision: "FAIL",
      reasons: [{ name: "no_critical_regression", passed: false, observed: "3", message: "3 critical regressions" }],
    });
    const api = {
      getComparison: vi.fn().mockResolvedValue({
        id: "comp-1",
        project_id: "p-1",
        baseline_run_id: "r-1",
        candidate_run_id: "r-2",
        dataset_version_id: "ds-1",
      }),
      getProject: vi.fn().mockResolvedValue({
        id: "p-1",
        name: "Invoice Project",
        archived_at: null,
      }),
      listReleasePolicies: vi.fn().mockResolvedValue({
        items: [{ id: "pol-1", name: "mvp-gate", rules: {}, enabled: true }],
        total: 1,
      }),
      getReleaseDecision: vi.fn().mockRejectedValue(new ApiClientError(404, "not_found", "Missing")),
      applyReleaseDecision,
      getComparisonReportMarkdown: vi
        .fn()
        .mockRejectedValueOnce(new ApiClientError(409, "decision_required", "Decision required"))
        .mockResolvedValueOnce("# Report\n<script>alert(1)</script>"),
    } as unknown as ChangeGuardApiClient;

    const { container } = render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/comparisons/comp-1/decision"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText(/Synthetic replay notice/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Load Markdown Report" }));
    expect(await screen.findByText(/Apply a release policy decision first/i)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Apply release decision" }));
    expect(await screen.findByText("3 critical regressions")).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Load Markdown Report" }));
    expect(await screen.findByText(/<script>alert\(1\)<\/script>/)).toBeInTheDocument();
    expect(container.querySelector("script")).toBeNull();
  });
});
