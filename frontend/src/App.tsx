import type { ReactElement } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { getToken } from "./api/client";
import AppPage from "./pages/AppPage";
import GroupOrderPage from "./pages/GroupOrderPage";
import LoginPage from "./pages/LoginPage";

function RequireAuth({ children }: { children: ReactElement }) {
  if (!getToken()) {
    return <Navigate to="/login" replace />;
  }
  return children;
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/group/:code" element={<GroupOrderPage />} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppPage />
            </RequireAuth>
          }
        />
        <Route
          path="*"
          element={<Navigate to={getToken() ? "/app" : "/login"} replace />}
        />
      </Routes>
    </BrowserRouter>
  );
}
