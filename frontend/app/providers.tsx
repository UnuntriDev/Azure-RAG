"use client";

import { GoogleOAuthProvider } from "@react-oauth/google";
import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState } from "react";

import {
  AUTH_ENABLED,
  fetchMe,
  googleClientId,
  loginWithGoogle,
  logoutSession,
} from "@/lib/auth";
import type { UserInfo } from "@/lib/auth";

interface AuthContextValue {
  user: { name: string; email: string; picture: string } | null;
  /** The saved session is still being checked, so "no user" does not mean signed out yet. */
  loading: boolean;
  sessionExpired: boolean;
  login: (idToken: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue>({
  user: null,
  loading: false,
  sessionExpired: false,
  login: async () => {},
  logout: () => {},
});

export function useAuthContext() {
  return useContext(AuthContext);
}

function AuthContextProvider({ children }: { children: React.ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<AuthContextValue["user"]>(null);
  const [sessionExpired, setSessionExpired] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetchMe()
      .then((info) => {
        if (info) setUser({ name: info.name, email: info.email, picture: info.picture });
      })
      .catch(() => {
        // Network error during session restore → stay logged out, no crash.
      })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    // Signed out already: a late 401 must not turn a logout into an expired session.
    if (!user) return;
    function onExpired() {
      setUser(null);
      setSessionExpired(true);
      queryClient.clear();
    }
    window.addEventListener("auth:expired", onExpired);
    return () => window.removeEventListener("auth:expired", onExpired);
  }, [user, queryClient]);

  async function login(idToken: string) {
    const info: UserInfo = await loginWithGoogle(idToken);
    queryClient.clear();
    setSessionExpired(false);
    setUser({ name: info.name, email: info.email, picture: info.picture });
  }

  function logout() {
    // Clear UI immediately; the cookie-clearing request is best-effort.
    setUser(null);
    queryClient.clear();
    void logoutSession().catch(() => {});
  }

  return (
    <AuthContext.Provider value={{ user, loading, sessionExpired, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 5_000 } },
      }),
  );

  return (
    <QueryClientProvider client={queryClient}>
      {AUTH_ENABLED ? (
        <GoogleOAuthProvider clientId={googleClientId}>
          <AuthContextProvider>{children}</AuthContextProvider>
        </GoogleOAuthProvider>
      ) : (
        children
      )}
    </QueryClientProvider>
  );
}
