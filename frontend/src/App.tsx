import { Navigate, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { useAuth } from "./lib/auth";
import {
  ApprovalsPage,
  AuditPage,
  BenchmarksPage,
  ExecutionsPage,
  LoginPage,
  ObservabilityPage,
  OverviewPage,
  PlannerPage,
  RecoveryPage,
  SettingsPage,
  SpeculationPage,
  ToolsPage,
  WorkflowsPage,
} from "./pages/Pages";

export function App() {
  const { session, can } = useAuth();
  if (!session) return <LoginPage />;
  return (
    <Layout>
      <Routes>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/workflows" element={<WorkflowsPage />} />
        <Route path="/planner" element={<PlannerPage />} />
        <Route path="/executions" element={<ExecutionsPage />} />
        <Route path="/speculation" element={<SpeculationPage />} />
        <Route path="/approvals" element={<ApprovalsPage />} />
        <Route path="/recovery" element={<RecoveryPage />} />
        <Route path="/tools" element={<ToolsPage />} />
        <Route path="/benchmarks" element={<BenchmarksPage />} />
        <Route path="/observability" element={<ObservabilityPage />} />
        <Route path="/audit" element={can("audit") ? <AuditPage /> : <Navigate to="/" replace />} />
        <Route path="/settings" element={can("admin") ? <SettingsPage /> : <Navigate to="/" replace />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Routes>
    </Layout>
  );
}
