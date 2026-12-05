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

describe("T42 Comparison dashboard and regression filters", () => {
  it("shows summary denominators, filters regressions via API params, and links to failure detail", async () => {
    const listRegressions = vi.fn().mockResolvedValue({
      items: [
        {
          id: "reg-1",
          comparison_id: "comp-1",
          test_case_id: "11111111-1111-1111-1111-111111111111",
          field_path: "total_amount",
          baseline_passed: true,
          candidate_passed: false,
          classification: "REGRESSION",
          severity: "critical",
          explanation: "total_amount regressed",
          details: {},
          created_at: "2026-12-01T00:00:00Z",
        },
      ],
      total: 1,
    });
    const api = {
      getComparison: vi.fn().mockResolvedValue({
        id: "comp-1",
        project_id: "p-1",
        baseline_run_id: "r-base-1111",
        candidate_run_id: "r-cand-2222",
        dataset_version_id: "ds-1",
        status: "COMPLETED",
        evaluator_version: "0.1.0",
        summary: {
          case_count: 25,
          baseline: { fields_passed: 173, fields_total: 175 },
          candidate: { fields_passed: 170, fields_total: 175 },
          counts: { REGRESSION: 3, IMPROVED: 1, EXECUTION_ERROR: 0, MISSING_RESULT: 0 },
          regressions_by_severity: { critical: 3 },
        },
        created_at: "2026-12-01T00:00:00Z",
      }),
      listRegressions,
    } as unknown as ChangeGuardApiClient;

    render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/comparisons/comp-1"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText("173/175 fields")).toBeInTheDocument();
    expect(screen.getByText("170/175 fields")).toBeInTheDocument();
    expect(screen.getByText("3 (3 critical)")).toBeInTheDocument();

    const inspectLink = screen.getByRole("link", { name: "Inspect" });
    expect(inspectLink).toHaveAttribute(
      "href",
      "/comparisons/comp-1/cases/11111111-1111-1111-1111-111111111111?field=total_amount"
    );

    await userEvent.selectOptions(screen.getByLabelText("Severity"), "critical");
    await userEvent.selectOptions(screen.getByLabelText("Classification"), "REGRESSION");
    expect(listRegressions).toHaveBeenLastCalledWith(
      "comp-1",
      expect.objectContaining({ severity: "critical", classification: "REGRESSION" })
    );
  });

  it("surfaces server 422 dataset mismatch on comparison creation", async () => {
    const api = {
      getProject: vi.fn().mockResolvedValue({
        id: "p-1",
        name: "Invoice Project",
        description: null,
        document_type: "invoice",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
        archived_at: null,
      }),
      listEvaluationRuns: vi.fn().mockResolvedValue({
        items: [
          { id: "r-1", status: "COMPLETED", dataset_version_id: "ds-1" },
          { id: "r-2", status: "COMPLETED", dataset_version_id: "ds-2" },
        ],
        total: 2,
      }),
      createComparison: vi
        .fn()
        .mockRejectedValue(
          new ApiClientError(422, "dataset_mismatch", "Baseline and candidate runs must use the same dataset version")
        ),
    } as unknown as ChangeGuardApiClient;

    render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/projects/p-1/comparisons"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    await userEvent.click(await screen.findByRole("button", { name: "Compare runs" }));
    expect(
      await screen.findByText(/Baseline and candidate runs must use the same dataset version/i)
    ).toBeInTheDocument();
  });
});
