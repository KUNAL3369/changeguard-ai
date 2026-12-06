import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  ChangeGuardApiClient,
  redactSecrets,
  resolveApiBaseUrl,
  resolveTrustedDownloadUrl,
} from "./api/client";
import { AuthProvider, type AuthAdapter, type AuthSession } from "./auth/AuthContext";
import { AppRoutes } from "./App";

function createMockAuth(initial: AuthSession | null = null): AuthAdapter {
  let current = initial;
  const listeners = new Set<(s: AuthSession | null) => void>();
  return {
    isConfigured: true,
    async getSession() {
      return current;
    },
    async signInWithPassword(email) {
      current = { accessToken: "header.payload.sig", user: { id: "u-1", email } };
      listeners.forEach((cb) => cb(current));
      return current;
    },
    async signOut() {
      current = null;
      listeners.forEach((cb) => cb(null));
    },
    onAuthStateChange(cb) {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
  };
}

describe("T38 Frontend scaffold, API client, and auth", () => {
  it("redirects unauthenticated users to /login and supports sign-in + sign-out", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ items: [{ id: "p-1", name: "Invoice Ops" }], total: 1 }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    const auth = createMockAuth(null);
    const api = new ChangeGuardApiClient({
      baseUrl: "",
      getToken: () => "header.payload.sig",
      fetchImpl: fetchMock,
    });

    render(
      <AuthProvider adapter={auth} apiClient={api}>
        <MemoryRouter initialEntries={["/projects"]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>
    );

    expect(await screen.findByRole("heading", { name: /Sign in to ChangeGuard AI/i })).toBeInTheDocument();

    await userEvent.type(screen.getByLabelText("Email"), "kunal@example.com");
    await userEvent.type(screen.getByLabelText("Password"), "secret-password");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Invoice Ops")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Skip to main content" })).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("heading", { name: /Sign in to ChangeGuard AI/i })).toBeInTheDocument();
  });

  it("signs out on 401 and redacts tokens/signed URLs in errors", async () => {
    const onUnauthorized = vi.fn();
    const api = new ChangeGuardApiClient({
      baseUrl: "https://api.example.com",
      getToken: () => "secret.jwt.token",
      onUnauthorized,
      fetchImpl: vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            error: {
              code: "unauthenticated",
              message: "Bad Bearer secret.jwt.token cg_pat_abc123 /api/v1/documents/11111111-1111-1111-1111-111111111111/content?sig=topsecret",
              details: {},
            },
          }),
          { status: 401, headers: { "Content-Type": "application/json" } }
        )
      ),
    });

    await expect(api.listProjects()).rejects.toMatchObject({
      status: 401,
      code: "unauthenticated",
    });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);

    const redacted = redactSecrets(
      "Bearer a.b.c cg_pat_12345 /api/v1/documents/11111111-1111-1111-1111-111111111111/content?exp=1&sig=xyz",
      "secret.jwt.token"
    );
    expect(redacted).not.toContain("a.b.c");
    expect(redacted).not.toContain("12345");
    expect(redacted).not.toContain("sig=xyz");

    expect(() => resolveApiBaseUrl("https://user:pass@api.example.com")).toThrow();
    expect(() => resolveApiBaseUrl("https://api.example.com/v1")).toThrow();
    expect(() => resolveTrustedDownloadUrl("//evil.com/p", "")).toThrow();
    expect(() => resolveTrustedDownloadUrl("javascript:alert(1)", "")).toThrow();

    // Network failure produces safe ApiClientError
    const netApi = new ChangeGuardApiClient({
      baseUrl: "",
      getToken: () => "secret.jwt.token",
      fetchImpl: vi.fn().mockRejectedValue(new Error("Failed to connect with secret.jwt.token")),
    });
    await expect(netApi.listProjects()).rejects.toBeInstanceOf(ApiClientError);
    await waitFor(async () => {
      await expect(netApi.listProjects()).rejects.toThrow(/Failed to connect with \*\*\*REDACTED\*\*\*/);
    });
  });
});
