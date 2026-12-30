import { useBrowserTimezone } from "./hooks/useBrowserTimezone";
import { BrowserRouter, Routes, Route, Navigate, useLocation } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClient } from "./queryClient";
import { AppToaster } from "./components/AppToaster";
import { LandingPage } from "./pages/Landing";
import { PrivacyPage } from "./pages/Privacy";
import { TermsPage } from "./pages/Terms";
import { CookiesPage } from "./pages/Cookies";
import { LoginPage } from "./pages/Login";
import { ForgotPasswordPage } from "./pages/ForgotPassword";
import { ResetPasswordPage } from "./pages/ResetPassword";
import { Dashboard } from "./pages/Dashboard";
import { JobChatPage } from "./pages/JobChatPage";
import { KanbanPage } from "./pages/Kanban";
import { SettingsPage } from "./pages/Settings";
import { NotFound } from "./components/NotFound";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { WelcomePage } from "./pages/Welcome";
import { MfaRequiredPage } from "./components/MfaSetup";
import { Navbar } from "./components/Navbar";
import { AnnouncementBar } from "./components/AnnouncementBar";
import { WelcomeModal } from "./components/WelcomeModal";
import { SetupTour } from "./components/SetupTour";
import { MfaNudge } from "./components/MfaNudge";
import { useAuthStore } from "./hooks/useStores";
import { authApi } from "./api";
import { useEffect, useState } from "react";
import { loginUrlFor } from "./utils/safeRedirect";

/** The page, or a way to try again when the account request failed: without the account
 * the pages wait for it forever. */
function Account({ children }: { children: React.ReactNode }) {
  const failed = useAuthStore((s) => s.loadFailed && !s.user);
  if (!failed) return <>{children}</>;
  return (
    <div className="card" role="alert" style={{ margin: "var(--space-8) auto", maxWidth: 420 }}>
      <div style={{ padding: "var(--space-6)", textAlign: "center" }}>
        <p>Could not load your account.</p>
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => useAuthStore.setState({ loadFailed: false })}
        >
          Try again
        </button>
      </div>
    </div>
  );
}

function Layout({ children }: { children: React.ReactNode }) {
  const [showWelcome, setShowWelcome] = useState(false);
  useBrowserTimezone();
  return (
    <div className="app-shell">
      <Navbar onHelpClick={() => setShowWelcome(true)} />
      <AnnouncementBar />
      <MfaNudge />
      <main className="app-main">
        <Account>{children}</Account>
      </main>
      <SetupTour />
      <WelcomeModal forceOpen={showWelcome} onClose={() => setShowWelcome(false)} />
    </div>
  );
}

function Protected({ children, bare }: { children: React.ReactNode; bare?: boolean }) {
  const token = useAuthStore((s) => s.token);
  const user = useAuthStore((s) => s.user);
  const location = useLocation();
  if (!token) return <Navigate to={loginUrlFor(location)} replace />;
  if (user?.isAdmin && !user.mfaEnabled)
    return (
      <MfaRequiredPage
        onDone={() =>
          authApi
            .me()
            .then((u) => useAuthStore.getState().setUser(u))
            .catch(() => {})
        }
      />
    );
  return bare ? <Account>{children}</Account> : <Layout>{children}</Layout>;
}

/** Unknown address. Signed-in people keep the navigation bar; everyone gets a way home. */
function NotFoundPage() {
  const token = useAuthStore((s) => s.token);
  return token ? (
    <Layout>
      <NotFound />
    </Layout>
  ) : (
    <NotFound />
  );
}

function Home() {
  const token = useAuthStore((s) => s.token);
  const user = useAuthStore((s) => s.user);
  if (!token) return <LandingPage />;
  if (user?.isAdmin && !user.mfaEnabled)
    return (
      <MfaRequiredPage
        onDone={() =>
          authApi
            .me()
            .then((u) => useAuthStore.getState().setUser(u))
            .catch(() => {})
        }
      />
    );
  return (
    <Layout>
      <Dashboard />
    </Layout>
  );
}

export default function App() {
  const { token, setUser, user, loadFailed } = useAuthStore();

  useEffect(() => {
    if (token && !user && !loadFailed) {
      authApi
        .me()
        .then(setUser)
        .catch(() => useAuthStore.setState({ loadFailed: true }));
    }
  }, [token, user, loadFailed, setUser]);

  return (
    <QueryClientProvider client={queryClient}>
      {/* <BrowserRouter> */}
      <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <ErrorBoundary>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/forgot-password" element={<ForgotPasswordPage />} />
            <Route path="/reset-password" element={<ResetPasswordPage />} />
            <Route path="/privacy" element={<PrivacyPage />} />
            <Route path="/terms" element={<TermsPage />} />
            <Route path="/cookies" element={<CookiesPage />} />
            <Route path="/" element={<Home />} />
            <Route
              path="/jobs/:jobId"
              element={
                <Protected>
                  <JobChatPage />
                </Protected>
              }
            />
            <Route
              path="/kanban"
              element={
                <Protected>
                  <KanbanPage />
                </Protected>
              }
            />
            <Route
              path="/settings"
              element={
                <Protected>
                  <SettingsPage />
                </Protected>
              }
            />
            <Route
              path="/welcome"
              element={
                <Protected bare>
                  <WelcomePage />
                </Protected>
              }
            />
            <Route path="/settings-preview" element={<Navigate to="/settings" replace />} />
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </ErrorBoundary>
      </BrowserRouter>
      <AppToaster />
    </QueryClientProvider>
  );
}
