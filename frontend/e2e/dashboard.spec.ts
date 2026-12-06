import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("full ChangeGuard M7 dashboard journey, accessibility, and responsive viewports", async ({
  page,
}) => {
  const consoleErrors: string[] = [];
  const pageErrors: string[] = [];
  page.on("console", (msg) => {
    if (
      msg.type() === "error" &&
      !msg.text().includes("Failed to load resource: the server responded with a status of 404")
    ) {
      consoleErrors.push(msg.text());
    }
  });
  page.on("pageerror", (err) => {
    pageErrors.push(err.message);
  });

  // Mock Supabase Auth HTTP endpoints (no live Supabase account required)
  await page.route("https://mock.supabase.co/auth/v1/**", async (route) => {
    const url = route.request().url();
    if (url.includes("/token")) {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          access_token: "header.payload.sig",
          token_type: "bearer",
          expires_in: 3600,
          refresh_token: "refresh-tok",
          user: { id: "00000000-0000-0000-0000-000000000001", email: "qa@changeguard.local" },
        }),
      });
      return;
    }
    if (url.includes("/logout")) {
      await route.fulfill({ status: 204, body: "" });
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: "{}" });
  });

  // In-memory mock API state
  const projects: Record<string, unknown>[] = [];
  const documents: Record<string, unknown>[] = [];
  const testCases: Record<string, unknown>[] = [];
  const datasets: Record<string, unknown>[] = [];
  const workflows: Record<string, unknown>[] = [];
  const runs: Record<string, Record<string, unknown>> = {};
  let runPollCount = 0;
  let decisionRow: Record<string, unknown> | null = null;

  await page.route("**/api/v1/**", async (route) => {
    const req = route.request();
    const method = req.method();
    const url = new URL(req.url());
    const path = url.pathname;

    if (method === "GET" && path === "/api/v1/projects") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: projects, total: projects.length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects") {
      const p = {
        id: "proj-1",
        name: "E2E Invoice Project",
        description: "Browser E2E",
        document_type: "invoice",
        created_at: "2026-12-06T00:00:00Z",
        updated_at: "2026-12-06T00:00:00Z",
        archived_at: null,
      };
      projects.push(p);
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(p) });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(projects[0]),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/documents") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: documents, total: documents.length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/documents") {
      const doc = {
        id: "doc-1",
        original_filename: "inv-001.pdf",
        size_bytes: 1024,
        sha256: "abcdef0123456789abcdef0123456789",
        page_count: 1,
        created_at: "2026-12-06T00:00:00Z",
      };
      documents.push(doc);
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(doc) });
      return;
    }
    if (method === "GET" && path === "/api/v1/documents/doc-1/download") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          url: "/api/v1/documents/doc-1/content?exp=999999&sig=e2ecap",
          expires_in: 300,
        }),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/test-cases") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: testCases, total: testCases.length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/test-cases") {
      const tc = {
        id: "case-1",
        name: "inv-001",
        document_id: "doc-1",
        tags: ["normal"],
        current_expected: {
          version: 1,
          expected_json: { total_amount: "1671.43", tax_amount: null },
          created_at: "2026-12-06T00:00:00Z",
        },
        created_at: "2026-12-06T00:00:00Z",
      };
      testCases.push(tc);
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(tc) });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/datasets") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: datasets, total: datasets.length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/datasets") {
      const ds = {
        id: "ds-1",
        version_number: 1,
        name: "baseline-set",
        description: null,
        case_count: 1,
        field_specs: {},
        created_at: "2026-12-06T00:00:00Z",
      };
      datasets.push(ds);
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(ds) });
      return;
    }
    if (method === "GET" && path === "/api/v1/datasets/ds-1/cases") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([
          {
            test_case_id: "case-1",
            name: "inv-001",
            document_id: "doc-1",
            expected_output_id: "exp-1",
            expected_json: { total_amount: "1671.43", tax_amount: null },
          },
        ]),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/workflow-versions") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: workflows, total: workflows.length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/workflow-versions") {
      const body = JSON.parse(req.postData() ?? "{}") as { name: string };
      const wf = {
        id: `wf-${workflows.length + 1}`,
        project_id: "proj-1",
        version_number: workflows.length + 1,
        name: body.name,
        provider: "replay",
        model_identifier: "replay-v1",
        prompt_template: "Extract",
        prompt_hash: "abcdef1234567890",
        extraction_schema: {},
        config: {},
        notes: null,
        is_baseline: false,
        created_at: "2026-12-06T00:00:00Z",
      };
      workflows.push(wf);
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(wf) });
      return;
    }
    if (method === "POST" && path === "/api/v1/workflow-versions/wf-1/mark-baseline") {
      (workflows[0] as Record<string, unknown>).is_baseline = true;
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(workflows[0]),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/evaluation-runs") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ items: Object.values(runs), total: Object.keys(runs).length }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/evaluation-runs") {
      const id = `run-${Object.keys(runs).length + 1}`;
      runs[id] = {
        id,
        project_id: "proj-1",
        dataset_version_id: "ds-1",
        workflow_version_id: "wf-1",
        status: "PENDING",
        total_cases: 1,
        completed_cases: 0,
        failed_cases: 0,
        total_latency_ms: null,
        created_at: "2026-12-06T00:00:00Z",
      };
      await route.fulfill({ status: 202, contentType: "application/json", body: JSON.stringify(runs[id]) });
      return;
    }
    if (method === "GET" && path.startsWith("/api/v1/evaluation-runs/") && !path.endsWith("/results")) {
      const id = path.split("/").pop()!;
      runPollCount += 1;
      if (runPollCount >= 1) {
        runs[id]!.status = "COMPLETED";
        runs[id]!.completed_cases = 1;
        runs[id]!.total_latency_ms = 250;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(runs[id]) });
      return;
    }
    if (method === "GET" && path.endsWith("/results")) {
      const isCand = path.includes("run-2");
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "cr-1",
              test_case_id: "case-1",
              status: "SUCCEEDED",
              attempts: 1,
              execution_error: null,
              field_evaluations: [
                {
                  field_path: "total_amount",
                  expected_value: "1671.43",
                  actual_value: isCand ? "999.00" : "1671.43",
                  actual_state: "present",
                  passed: !isCand,
                  failure_reason: isCand ? "tolerance_exceeded" : null,
                  evidence: { page: 1, quote: "Amount Due: 999.00" },
                  evidence_verified: !isCand,
                },
              ],
            },
          ],
          total: 1,
        }),
      });
      return;
    }
    if (method === "POST" && path === "/api/v1/projects/proj-1/comparisons") {
      await route.fulfill({
        status: 201,
        contentType: "application/json",
        body: JSON.stringify({
          id: "comp-1",
          project_id: "proj-1",
          baseline_run_id: "run-1",
          candidate_run_id: "run-2",
          dataset_version_id: "ds-1",
          status: "COMPLETED",
          evaluator_version: "0.1.0",
          summary: {
            case_count: 1,
            baseline: { fields_passed: 1, fields_total: 1 },
            candidate: { fields_passed: 0, fields_total: 1 },
            counts: { REGRESSION: 1, IMPROVED: 0, EXECUTION_ERROR: 0, MISSING_RESULT: 0 },
            regressions_by_severity: { critical: 1 },
          },
          created_at: "2026-12-06T00:00:00Z",
        }),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/comparisons/comp-1") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          id: "comp-1",
          project_id: "proj-1",
          baseline_run_id: "run-1",
          candidate_run_id: "run-2",
          dataset_version_id: "ds-1",
          status: "COMPLETED",
          evaluator_version: "0.1.0",
          summary: {
            case_count: 1,
            baseline: { fields_passed: 1, fields_total: 1 },
            candidate: { fields_passed: 0, fields_total: 1 },
            counts: { REGRESSION: 1, IMPROVED: 0, EXECUTION_ERROR: 0, MISSING_RESULT: 0 },
            regressions_by_severity: { critical: 1 },
          },
          created_at: "2026-12-06T00:00:00Z",
        }),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/comparisons/comp-1/regressions") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [
            {
              id: "reg-1",
              comparison_id: "comp-1",
              test_case_id: "case-1",
              field_path: "total_amount",
              baseline_passed: true,
              candidate_passed: false,
              classification: "REGRESSION",
              severity: "critical",
              explanation: "total_amount regressed",
              details: { expected: "1671.43", baseline_actual: "1671.43", candidate_actual: "999.00" },
              created_at: "2026-12-06T00:00:00Z",
            },
          ],
          total: 1,
        }),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/projects/proj-1/release-policies") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          items: [{ id: "pol-1", project_id: "proj-1", name: "mvp-gate", rules: {}, enabled: true }],
          total: 1,
        }),
      });
      return;
    }
    if (method === "GET" && path === "/api/v1/comparisons/comp-1/release-decision") {
      if (!decisionRow) {
        await route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ error: { code: "not_found", message: "Missing" } }) });
        return;
      }
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(decisionRow) });
      return;
    }
    if (method === "POST" && path === "/api/v1/comparisons/comp-1/release-decision") {
      decisionRow = {
        id: "dec-1",
        comparison_id: "comp-1",
        policy_id: "pol-1",
        policy_snapshot: {},
        decision: "FAIL",
        reasons: [{ name: "no_critical_regression", passed: false, observed: "1", message: "1 critical regression" }],
        created_at: "2026-12-06T00:00:00Z",
      };
      await route.fulfill({ status: 201, contentType: "application/json", body: JSON.stringify(decisionRow) });
      return;
    }
    if (method === "GET" && path === "/api/v1/comparisons/comp-1/report") {
      await route.fulfill({
        status: 200,
        contentType: "text/markdown",
        body: "# ChangeGuard Report\n<script>window.__xss=true</script>",
      });
      return;
    }
    await route.fulfill({ status: 404, contentType: "application/json", body: "{}" });
  });

  // 1-3: Protected route redirects unauthenticated user to /login
  await page.goto("/projects");
  await expect(page.getByRole("heading", { name: /Sign in to ChangeGuard AI/i })).toBeVisible();
  const loginA11y = await new AxeBuilder({ page }).analyze();
  expect(loginA11y.violations).toEqual([]);

  // 4-6: Login and create project
  await page.getByLabel("Email").fill("qa@changeguard.local");
  await page.getByLabel("Password").fill("test-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Projects" })).toBeVisible();

  await page.getByLabel("Project name").fill("E2E Invoice Project");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("link", { name: "E2E Invoice Project" }).click();

  // 7-8: Project detail & PDF upload
  await expect(page.getByRole("heading", { name: /E2E Invoice Project/i })).toBeVisible();
  await page.getByLabel("PDF file").setInputFiles({
    name: "inv-001.pdf",
    mimeType: "application/pdf",
    buffer: Buffer.from("%PDF-1.4"),
  });
  await page.getByRole("button", { name: "Upload PDF" }).click();
  await expect(page.getByText("inv-001.pdf")).toBeVisible();

  // 9: Cases & Datasets
  await page.getByRole("link", { name: /Cases & Datasets/i }).click();
  await page.getByLabel("Case name").fill("inv-001");
  await page.getByRole("button", { name: "Create test case" }).click();
  await page.getByLabel("Select inv-001").check();
  await page.getByLabel("Dataset name").fill("baseline-set");
  await page.getByRole("button", { name: "Create dataset version" }).click();
  await expect(page.getByText(/baseline-set \(v1\)/)).toBeVisible();

  // 10-13: Workflows, baseline, run creation & polling
  await page.getByRole("link", { name: /Workflows & Runs/i }).click();
  await page.getByLabel("Workflow name").fill("Replay v1");
  await page.getByRole("button", { name: "Create workflow version" }).click();
  await page.getByRole("button", { name: "Mark baseline" }).click();
  await expect(page.getByText("BASELINE", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Start evaluation run" }).click();
  await expect(page.getByText("COMPLETED", { exact: true })).toBeVisible({ timeout: 10_000 });

  // 14-16: Comparison dashboard, filters, and failure detail + evidence triad
  await page.goto("/comparisons/comp-1");
  await expect(page.getByText("1 (1 critical)")).toBeVisible();
  const compA11y = await new AxeBuilder({ page }).analyze();
  expect(compA11y.violations).toEqual([]);

  await page.getByLabel("Severity").selectOption("critical");
  await page.getByRole("link", { name: "Inspect" }).click();
  await expect(page.getByText("Amount Due: 999.00")).toBeVisible();
  await expect(page.getByText("UNVERIFIED")).toBeVisible();
  await page.getByRole("button", { name: "Open source PDF" }).click();
  await expect(page.getByRole("link", { name: "View Invoice PDF" })).toBeVisible();

  // 17-18: Release decision & escaped Markdown report
  await page.goto("/comparisons/comp-1/decision");
  await page.getByRole("button", { name: "Apply release decision" }).click();
  await expect(page.getByText("1 critical regression")).toBeVisible();
  await page.getByRole("button", { name: "Load Markdown Report" }).click();
  await expect(page.getByText(/<script>window\.__xss=true<\/script>/)).toBeVisible();
  expect(await page.evaluate(() => (window as unknown as { __xss?: boolean }).__xss)).toBeUndefined();

  // Responsive viewport checks (tablet + mobile)
  await page.setViewportSize({ width: 768, height: 1024 });
  await expect(page.getByRole("heading", { level: 1, name: /Release Decision/i })).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  await expect(page.getByRole("heading", { level: 1, name: /Release Decision/i })).toBeVisible();

  // 19-20: Sign out blocks protected routes & zero uncaught errors
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: /Sign in to ChangeGuard AI/i })).toBeVisible();
  expect(consoleErrors).toEqual([]);
  expect(pageErrors).toEqual([]);
});
