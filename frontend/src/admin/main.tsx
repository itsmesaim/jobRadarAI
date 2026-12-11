import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { QueryClientProvider } from "@tanstack/react-query";
import { AppToaster } from "../components/AppToaster";
import { queryClient } from "../queryClient";
import { LoginPage } from "../pages/Login";
import { AdminApp } from "./AdminApp";
import { useAuthStore } from "../hooks/useStores";
import { authApi } from "../api";
import { loginUrlFor } from "../utils/safeRedirect";
import { applyTheme, getInitialTheme } from "../utils/theme";
import "../index.css";

applyTheme(getInitialTheme());

function Guarded() {
  const { token, user, setUser } = useAuthStore();
  const location = useLocation();

  React.useEffect(() => {
    if (token && !user)
      authApi
        .me()
        .then(setUser)
        .catch(() => {});
  }, [token, user, setUser]);

  if (!token) return <Navigate to={loginUrlFor(location)} replace />;
  return <AdminApp />;
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route path="/" element={<Guarded />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
      <AppToaster top={16} />
    </QueryClientProvider>
  </React.StrictMode>,
);
