import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiClientError, ChangeGuardApiClient } from "../api/client";
import { AuthProvider, type AuthAdapter } from "../auth/AuthContext";
import { AppRoutes } from "../App";

const mockAuth: AuthAdapter = {
  isConfigured: true,
  async getSession() {
    return { accessToken: "jwt-token", user: { id: "u-1", email: "owner@example.com" } };
  },
  async signInWithPassword() {
    throw new Error("unused");
  },
  async signOut() {},
  onAuthStateChange() {
    return () => {};
  },
};

function renderWithClient(apiClient: ChangeGuardApiClient, initialEntry: string) {
  return render(
    <AuthProvider adapter={mockAuth} apiClient={apiClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>
  );
}

describe("T39 Project management and secure PDF upload", () => {
  it("lists and creates projects", async () => {
    const listProjects = vi
      .fn()
      .mockResolvedValueOnce({ items: [], total: 0 })
      .mockResolvedValueOnce({
        items: [
          {
            id: "p-1",
            name: "Acme Invoices",
            description: "Q1 invoices",
            document_type: "invoice",
            created_at: "2026-12-01T00:00:00Z",
            updated_at: "2026-12-01T00:00:00Z",
            archived_at: null,
          },
        ],
        total: 1,
      });
    const createProject = vi.fn().mockResolvedValue({ id: "p-1" });
    const api = { listProjects, createProject } as unknown as ChangeGuardApiClient;

    renderWithClient(api, "/projects");
    expect(await screen.findByText(/No projects found/i)).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Project name"), "Acme Invoices");
    await userEvent.type(screen.getByLabelText("Description (optional)"), "Q1 invoices");
    await userEvent.click(screen.getByRole("button", { name: "Create project" }));

    expect(createProject).toHaveBeenCalledWith({
      name: "Acme Invoices",
      description: "Q1 invoices",
      document_type: "invoice",
    });
    expect(await screen.findByText("Acme Invoices")).toBeInTheDocument();
  });

  it("handles PDF upload 409 duplicate, on-demand capability URL, and archived read-only state", async () => {
    const getProject = vi.fn().mockResolvedValue({
      id: "p-1",
      name: "Invoice Project",
      description: null,
      document_type: "invoice",
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
      archived_at: null,
    });
    const listDocuments = vi.fn().mockResolvedValue({
      items: [
        {
          id: "d-1",
          original_filename: "inv-001.pdf",
          size_bytes: 2048,
          sha256: "abcdef0123456789abcdef0123456789",
          page_count: 1,
          created_at: "2026-12-01T00:00:00Z",
        },
      ],
      total: 1,
    });
    const uploadDocument = vi.fn().mockRejectedValue(
      new ApiClientError(409, "duplicate_document", "Duplicate", { existing_document_id: "d-1" })
    );
    const getDocumentDownloadUrl = vi.fn().mockResolvedValue({
      url: "/api/v1/documents/d-1/content?exp=1700000000&sig=cap123",
      expires_in: 300,
    });

    const api = {
      baseUrl: "https://api.example.com",
      getProject,
      listDocuments,
      uploadDocument,
      getDocumentDownloadUrl,
    } as unknown as ChangeGuardApiClient;

    renderWithClient(api, "/projects/p-1");
    expect(await screen.findByText("inv-001.pdf")).toBeInTheDocument();

    const pdf = new File(["%PDF-1.4"], "inv-002.pdf", { type: "application/pdf" });
    await userEvent.upload(screen.getByLabelText("PDF file"), pdf);
    await userEvent.click(screen.getByRole("button", { name: "Upload PDF" }));
    expect(await screen.findByText(/Duplicate PDF detected.*d-1/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Get PDF link" }));
    const link = await screen.findByRole("link", { name: "Open PDF" });
    expect(link).toHaveAttribute(
      "href",
      "https://api.example.com/api/v1/documents/d-1/content?exp=1700000000&sig=cap123"
    );
    expect(localStorage.length).toBe(0);
  });

  it("disables writes on archived projects and shows 404 for foreign projects", async () => {
    const apiArchived = {
      baseUrl: "",
      getProject: vi.fn().mockResolvedValue({
        id: "p-arch",
        name: "Old Project",
        description: null,
        document_type: "invoice",
        created_at: "2026-12-01T00:00:00Z",
        updated_at: "2026-12-01T00:00:00Z",
        archived_at: "2026-12-02T00:00:00Z",
      }),
      listDocuments: vi.fn().mockResolvedValue({ items: [], total: 0 }),
    } as unknown as ChangeGuardApiClient;

    const { unmount } = renderWithClient(apiArchived, "/projects/p-arch");
    expect(await screen.findByText(/This project is archived/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Upload PDF" })).toBeDisabled();
    unmount();

    const api404 = {
      baseUrl: "",
      getProject: vi.fn().mockRejectedValue(new ApiClientError(404, "not_found", "Not found")),
      listDocuments: vi.fn().mockRejectedValue(new ApiClientError(404, "not_found", "Not found")),
    } as unknown as ChangeGuardApiClient;
    renderWithClient(api404, "/projects/foreign-id");
    expect(await screen.findByText(/Project not found or not accessible/i)).toBeInTheDocument();
  });
});
