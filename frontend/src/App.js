import "@/App.css";
import { lazy, Suspense } from "react";
import { BrowserRouter, Routes, Route, Navigate, useParams, useLocation } from "react-router-dom";
import { AuthProvider, useAuth } from "@/contexts/AuthContext";
import { isPlatformStaff } from "@/lib/permissions";
import { Toaster } from "@/components/ui/sonner";
import PageErrorBoundary from "@/components/PageErrorBoundary";
import { Lock } from "lucide-react";
import LoginPage from "@/pages/LoginPage";
import { ForgotPasswordPage, ResetPasswordPage } from "@/pages/PasswordResetPages";
import TeamPage from "@/pages/TeamPage";
import DashboardLayout, { useBusiness } from "@/components/layout/DashboardLayout";
import { POS_OPERATIONS } from "@/lib/posOperations";
import { POS_RESOURCE_MODULES, ROUTE_MODULES } from "@/lib/moduleAccess";

// Each page downloads when first opened instead of shipping the whole console in one bundle.
const SecurityPage = lazy(() => import("@/pages/SecurityPage"));
const ControlCenterPage = lazy(() => import("@/pages/ControlCenterPage"));
const DashboardPage = lazy(() => import("@/pages/DashboardPage"));
const ClientsPage = lazy(() => import("@/pages/ClientsPage"));
const BusinessesPage = lazy(() => import("@/pages/BusinessesPage"));
const OutletsPage = lazy(() => import("@/pages/OutletsPage"));
const ProductsPage = lazy(() => import("@/pages/ProductsPage"));
const ModulesPage = lazy(() => import("@/pages/ModulesPage"));
const UsersPage = lazy(() => import("@/pages/UsersPage"));
const SettingsPage = lazy(() => import("@/pages/SettingsPage"));
const FeatureFlagsPage = lazy(() => import("@/pages/FeatureFlagsPage"));
const AuditLogsPage = lazy(() => import("@/pages/AuditLogsPage"));
const IntegrationsPage = lazy(() => import("@/pages/IntegrationsPage"));
const PlansPage = lazy(() => import("@/pages/PlansPage"));
const SubscriptionsPage = lazy(() => import("@/pages/SubscriptionsPage"));
const POSAdminPage = lazy(() => import("@/pages/POSAdminPage"));
const POSOperationsPage = lazy(() => import("@/pages/POSOperationsPage"));
const POSBridgePage = lazy(() => import("@/pages/POSBridgePage"));
const BusinessControlPage = lazy(() => import("@/pages/BusinessControlPage"));
const NewBusinessWizard = lazy(() => import("@/pages/NewBusinessWizard"));
const ChangePlanPage = lazy(() => import("@/pages/ChangePlanPage"));
const PosCheckupPage = lazy(() => import("@/pages/PosCheckupPage"));
const SystemHealthPage = lazy(() => import("@/pages/SystemHealthPage"));

function PageLoading() {
  return (
    <div className="min-h-[50vh] flex items-center justify-center" role="status" aria-label="Loading page">
      <div className="w-8 h-8 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" />
    </div>
  );
}

function ProtectedRoute({ children }) {
  const { user, loading } = useAuth();
  const location = useLocation();
  if (loading) {
    return (
      <div className="min-h-screen bg-zinc-50 flex items-center justify-center">
        <div className="flex flex-col items-center gap-3">
          <div className="w-8 h-8 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" />
          <span className="text-sm text-zinc-500">Loading...</span>
        </div>
      </div>
    );
  }
  if (user === false) return <Navigate to="/login" replace />;
  // Mandatory MFA: an unenrolled platform account can only reach the enrollment page.
  if (user?.mfa_enrollment_required && location.pathname !== '/security') return <Navigate to="/security" replace />;
  return children;
}

function LockedModule({ moduleSlug }) {
  return (
    <div className="min-h-[60vh] flex items-center justify-center" data-testid="module-locked-page">
      <div className="text-center max-w-md">
        <div className="mx-auto mb-4 h-12 w-12 rounded-lg bg-zinc-100 text-zinc-500 flex items-center justify-center">
          <Lock className="h-5 w-5" />
        </div>
        <h2 className="text-xl font-heading font-semibold text-zinc-950">Module Disabled</h2>
        <p className="text-sm text-zinc-500 mt-2">Enable the {moduleSlug} module for this business to access this page.</p>
      </div>
    </div>
  );
}

function ModuleGate({ moduleSlug, children }) {
  const { user } = useAuth();
  const { selectedBusiness, isModuleEnabled, modulesLoading } = useBusiness();
  if (selectedBusiness && modulesLoading) {
    return (
      <div className="min-h-[50vh] flex items-center justify-center">
        <div className="w-8 h-8 border-2 border-blue-600 border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }
  if (selectedBusiness && !isPlatformStaff(user) && !isModuleEnabled(moduleSlug)) {
    return <LockedModule moduleSlug={moduleSlug} />;
  }
  return children;
}

function POSAdminGate() {
  const { resource } = useParams();
  return (
    <ModuleGate moduleSlug={POS_RESOURCE_MODULES[resource]}>
      {POS_OPERATIONS[resource] ? <POSOperationsPage /> : <POSAdminPage />}
    </ModuleGate>
  );
}

// Outside the console layout (sign-in, password pages) a crash still shows a message instead of a blank page.
function AppErrorBoundary({ children }) {
  const location = useLocation();
  return <PageErrorBoundary resetKey={location.pathname}>{children}</PageErrorBoundary>;
}

function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppErrorBoundary>
        <Suspense fallback={<PageLoading />}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route path="/reset-password" element={<ResetPasswordPage />} />
          <Route path="/" element={<ProtectedRoute><DashboardLayout /></ProtectedRoute>}>
            <Route index element={<DashboardPage />} />
            <Route path="control-center" element={<ControlCenterPage />} />
            <Route path="clients" element={<ClientsPage />} />
            <Route path="businesses" element={<BusinessesPage />} />
            <Route path="outlets" element={<ModuleGate moduleSlug={ROUTE_MODULES['/outlets']}><OutletsPage /></ModuleGate>} />
            <Route path="products" element={<ModuleGate moduleSlug={ROUTE_MODULES['/products']}><ProductsPage /></ModuleGate>} />
            <Route path="modules" element={<ModulesPage />} />
            <Route path="users" element={<ModuleGate moduleSlug={ROUTE_MODULES['/users']}><UsersPage /></ModuleGate>} />
            <Route path="settings" element={<ModuleGate moduleSlug={ROUTE_MODULES['/settings']}><SettingsPage /></ModuleGate>} />
            <Route path="feature-flags" element={<ModuleGate moduleSlug={ROUTE_MODULES['/feature-flags']}><FeatureFlagsPage /></ModuleGate>} />
            <Route path="audit-logs" element={<ModuleGate moduleSlug={ROUTE_MODULES['/audit-logs']}><AuditLogsPage /></ModuleGate>} />
            <Route path="integrations" element={<ModuleGate moduleSlug={ROUTE_MODULES['/integrations']}><IntegrationsPage /></ModuleGate>} />
            <Route path="pos-bridge" element={<ModuleGate moduleSlug={ROUTE_MODULES['/pos-bridge']}><POSBridgePage /></ModuleGate>} />
            <Route path="security" element={<SecurityPage />} />
            <Route path="team" element={<TeamPage />} />
            <Route path="plans" element={<PlansPage />} />
            <Route path="subscriptions" element={<ModuleGate moduleSlug={ROUTE_MODULES['/subscriptions']}><SubscriptionsPage /></ModuleGate>} />
            <Route path="business-control" element={<BusinessControlPage />} />
            <Route path="system-health" element={<SystemHealthPage />} />
            <Route path="new-business" element={<NewBusinessWizard />} />
            <Route path="change-plan" element={<ChangePlanPage />} />
            <Route path="pos-checkup" element={<PosCheckupPage />} />
            <Route path="pos-admin/:resource" element={<POSAdminGate />} />
          </Route>
          {/* An unknown or mistyped address returns to the console instead of a blank page. */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
        </AppErrorBoundary>
      </BrowserRouter>
      <Toaster position="top-right" richColors />
    </AuthProvider>
  );
}

export default App;
