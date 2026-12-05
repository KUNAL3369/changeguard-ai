import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { AuthProvider, type AuthAdapter } from "./auth/AuthContext";
import { LoginPage } from "./auth/LoginPage";
import type { ChangeGuardApiClient } from "./api/client";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { Layout } from "./components/Layout";
import { ProtectedRoute } from "./components/ProtectedRoute";
import { CasesDatasetsPage } from "./pages/CasesDatasetsPage";
import { ComparisonDetailPage } from "./pages/ComparisonDetailPage";
import { FailureDetailPage } from "./pages/FailureDetailPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { ProjectComparisonsPage } from "./pages/ProjectComparisonsPage";
import { ProjectDetailPage } from "./pages/ProjectDetailPage";
import { ProjectsPage } from "./pages/ProjectsPage";
import { ReleaseDecisionReportPage } from "./pages/ReleaseDecisionReportPage";
import { WorkflowsRunsPage } from "./pages/WorkflowsRunsPage";

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <ProtectedRoute>
            <Layout />
          </ProtectedRoute>
        }
      >
        <Route path="/" element={<Navigate to="/projects" replace />} />
        <Route path="/projects" element={<ProjectsPage />} />
        <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
        <Route path="/projects/:projectId/cases" element={<CasesDatasetsPage />} />
        <Route path="/projects/:projectId/workflows" element={<WorkflowsRunsPage />} />
        <Route path="/projects/:projectId/comparisons" element={<ProjectComparisonsPage />} />
        <Route path="/comparisons/:comparisonId" element={<ComparisonDetailPage />} />
        <Route
          path="/comparisons/:comparisonId/cases/:testCaseId"
          element={<FailureDetailPage />}
        />
        <Route
          path="/comparisons/:comparisonId/decision"
          element={<ReleaseDecisionReportPage />}
        />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  );
}

export function App({
  authAdapter,
  apiClient,
}: {
  authAdapter?: AuthAdapter;
  apiClient?: ChangeGuardApiClient;
}) {
  return (
    <ErrorBoundary>
      <AuthProvider adapter={authAdapter} apiClient={apiClient}>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </ErrorBoundary>
  );
}
