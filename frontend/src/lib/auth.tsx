import { createContext, useContext, useState, type ReactNode } from "react";
import { apiFetch, setAccessToken, type AuthSession } from "./api";

interface AuthContextValue {
  session: AuthSession | null;
  login: (email: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  can: (perm: "write" | "approve" | "admin" | "audit") => boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<AuthSession | null>(null);

  async function login(email: string, password: string) {
    const data = await apiFetch<{
      access_token: string;
      refresh_token: string;
      user_id?: string;
      tenant_id?: string;
      role?: string;
    }>("/api/v1/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    setAccessToken(data.access_token);
    const me = await apiFetch<{ user_id: string; tenant_id: string; role: string; email: string }>(
      "/api/v1/auth/me"
    );
    setSession({
      accessToken: data.access_token,
      refreshToken: data.refresh_token,
      userId: me.user_id,
      tenantId: me.tenant_id,
      role: me.role,
      email: me.email,
    });
  }

  async function logout() {
    try {
      await apiFetch("/api/v1/auth/logout", { method: "POST" });
    } catch {
      // Clear local session regardless of network failure
    }
    setAccessToken(null);
    setSession(null);
  }

  function can(perm: "write" | "approve" | "admin" | "audit"): boolean {
    const role = session?.role;
    if (!role) return false;
    if (role === "admin") return true;
    if (perm === "write") return role === "operator";
    if (perm === "approve") return role === "approver";
    if (perm === "audit") return role === "auditor";
    return false;
  }

  return (
    <AuthContext.Provider value={{ session, login, logout, can }}>{children}</AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
