import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ChangeGuardApiClient } from "../api/client";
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

afterEach(() => {
  vi.useRealTimers();
});

describe("T41 Workflow versions and evaluation run polling", () => {
  it("creates workflow, marks baseline, submits 202 run, and polls until COMPLETED", async () => {
    const createWorkflowVersion = vi.fn().mockResolvedValue({ id: "wf-2" });
    const markWorkflowBaseline = vi.fn().mockResolvedValue({ id: "wf-1", is_baseline: true });
    const createEvaluationRun = vi.fn().mockResolvedValue({
      id: "run-1",
      project_id: "p-1",
      dataset_version_id: "ds-1",
      workflow_version_id: "wf-1",
      status: "PENDING",
      total_cases: 25,
      completed_cases: 0,
      failed_cases: 0,
      total_latency_ms: null,
      created_at: "2026-12-01T00:00:00Z",
    });
    const getEvaluationRun = vi
      .fn()
      .mockResolvedValueOnce({
        id: "run-1",
        status: "RUNNING",
        total_cases: 25,
        completed_cases: 10,
        failed_cases: 0,
        total_latency_ms: null,
      })
      .mockResolvedValueOnce({
        id: "run-1",
        status: "COMPLETED",
        total_cases: 25,
        completed_cases: 25,
        failed_cases: 0,
        total_latency_ms: 1200,
      });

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
      listWorkflowVersions: vi.fn().mockResolvedValue({
        items: [
          {
            id: "wf-1",
            project_id: "p-1",
            version_number: 1,
            name: "Replay v1",
            provider: "replay",
            model_identifier: "replay-v1",
            prompt_template: "Extract",
            prompt_hash: "abcdef1234567890",
            extraction_schema: {},
            config: {},
            notes: null,
            is_baseline: false,
            created_at: "2026-12-01T00:00:00Z",
          },
        ],
        total: 1,
      }),
      listDatasets: vi.fn().mockResolvedValue({
        items: [
          {
            id: "ds-1",
            version_number: 1,
            name: "baseline-25",
            description: null,
            case_count: 25,
            field_specs: {},
            created_at: "2026-12-01T00:00:00Z",
          },
        ],
        total: 1,
      }),
      listEvaluationRuns: vi.fn().mockResolvedValue({ items: [], total: 0 }),
      createWorkflowVersion,
      markWorkflowBaseline,
      createEvaluationRun,
      getEvaluationRun,
    } as unknown as ChangeGuardApiClient;

    render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/projects/p-1/workflows"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect((await screen.findAllByText(/Replay v1 \(v1\)/)).length).toBeGreaterThanOrEqual(1);

    await userEvent.click(screen.getByRole("button", { name: "Mark baseline" }));
    expect(markWorkflowBaseline).toHaveBeenCalledWith("wf-1");

    vi.useFakeTimers({ shouldAdvanceTime: true });
    await userEvent.click(screen.getByRole("button", { name: "Start evaluation run" }));
    expect(createEvaluationRun).toHaveBeenCalledWith("p-1", {
      dataset_version_id: "ds-1",
      workflow_version_id: "wf-1",
    });
    expect(await screen.findByText("PENDING")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByText("RUNNING")).toBeInTheDocument();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2100);
    });
    expect(await screen.findByText("COMPLETED")).toBeInTheDocument();
    expect(screen.getByText("25/25 (errors: 0)")).toBeInTheDocument();
  });
});
