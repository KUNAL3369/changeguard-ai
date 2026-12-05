import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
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

describe("T40 Test cases, expected values, and immutable datasets", () => {
  it("appends expected output versions, preserves null/absent, validates tolerance, and inspects pinned cases", async () => {
    const replaceExpected = vi.fn().mockResolvedValue({
      version: 2,
      expected_json: { invoice_number: "INV-1", tax_amount: null },
      created_at: "2026-12-01T00:00:00Z",
    });
    const createDataset = vi.fn().mockResolvedValue({ id: "ds-1", version_number: 1 });
    const getDatasetCases = vi.fn().mockResolvedValue([
      {
        test_case_id: "c-1",
        name: "inv-001",
        document_id: "d-1",
        expected_output_id: "exp-1111-2222",
        expected_json: { total_amount: "1671.43", tax_amount: null },
      },
    ]);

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
      listDocuments: vi.fn().mockResolvedValue({
        items: [{ id: "d-1", original_filename: "inv-001.pdf", page_count: 1, size_bytes: 1000, sha256: "a", created_at: "2026-12-01T00:00:00Z" }],
        total: 1,
      }),
      listTestCases: vi.fn().mockResolvedValue({
        items: [
          {
            id: "c-1",
            name: "inv-001",
            document_id: "d-1",
            tags: ["normal"],
            current_expected: {
              version: 1,
              expected_json: { invoice_number: "INV-1", tax_amount: null, total_amount: "1671.43" },
              created_at: "2026-12-01T00:00:00Z",
            },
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
            name: "baseline-set",
            description: null,
            case_count: 1,
            field_specs: {},
            created_at: "2026-12-01T00:00:00Z",
          },
        ],
        total: 1,
      }),
      replaceExpected,
      createDataset,
      getDatasetCases,
    } as unknown as ChangeGuardApiClient;

    render(
      <AuthProvider adapter={mockAuth} apiClient={api}>
        <MemoryRouter initialEntries={["/projects/p-1/cases"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByText(/Existing dataset versions remain immutable/i)).toBeInTheDocument();

    // Edit expected output -> appends v2
    await userEvent.click(screen.getByRole("button", { name: "Edit expected" }));
    await userEvent.click(screen.getByRole("button", { name: "Save new expected version" }));
    expect(replaceExpected).toHaveBeenCalledTimes(1);
    expect(await screen.findByText(/Appended expected output v2/i)).toBeInTheDocument();

    // Select case and test invalid numeric tolerance validation
    await userEvent.click(screen.getByLabelText("Select inv-001"));
    await userEvent.type(screen.getByLabelText("Dataset name"), "ds-new");
    const tolInput = screen.getByLabelText("total_amount tolerance");
    await userEvent.clear(tolInput);
    await userEvent.type(tolInput, "-1");
    await userEvent.click(screen.getByRole("button", { name: "Create dataset version" }));
    expect(await screen.findByText(/must be a non-negative decimal string/i)).toBeInTheDocument();
    expect(createDataset).not.toHaveBeenCalled();

    // Inspect pinned dataset snapshot
    await userEvent.click(screen.getByRole("button", { name: "Inspect pins" }));
    expect(await screen.findByText(/Pinned snapshot: baseline-set \(v1\)/i)).toBeInTheDocument();
    expect(screen.getByText(/"total_amount":"1671.43"/)).toBeInTheDocument();
  });
});
