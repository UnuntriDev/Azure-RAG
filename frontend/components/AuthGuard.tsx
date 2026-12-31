"use client";

import { GoogleLogin } from "@react-oauth/google";
import { Loader2 } from "lucide-react";
import Image from "next/image";
import { toast } from "sonner";

import { useAuthContext } from "@/app/providers";
import { ApiError } from "@/lib/api";
import { AUTH_ENABLED } from "@/lib/auth";

/**
 * Wraps the app content. When auth is enabled:
 *  - logged-in users  → children
 *  - unauthenticated  → login screen with Google button
 *
 * When auth is disabled (NEXT_PUBLIC_GOOGLE_CLIENT_ID not set) → children directly.
 */
export function AuthGuard({ children }: { children: React.ReactNode }) {
  if (!AUTH_ENABLED) return <>{children}</>;
  return <AuthGate>{children}</AuthGate>;
}


function AuthGate({ children }: { children: React.ReactNode }) {
  const { user, loading, sessionExpired, login } = useAuthContext();

  if (user) return <>{children}</>;
  // Not the sign-in screen: on every reload it would flash at people who are signed in.
  if (loading) {
    return (
      <div role="status" className="flex min-h-screen items-center justify-center">
        <Loader2 className="size-6 animate-spin text-muted-foreground" />
        <span className="sr-only">Sprawdzam sesję…</span>
      </div>
    );
  }

  // Only a refusal comes with a reason for the user; a network or server fault does not.
  const loginFailed = (error?: unknown) =>
    toast.error(
      error instanceof ApiError && error.status < 500
        ? error.message
        : "Nie udało się zalogować. Spróbuj ponownie.",
    );

  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-8 px-4">
      <Image
        src="/logo_azure.png"
        alt="Azure RAG Assistant"
        width={288}
        height={192}
        className="h-24 w-auto object-contain"
        priority
      />

      <div className="text-center">
        <h1 className="text-2xl font-semibold text-foreground">
          Azure RAG Assistant
        </h1>
        <p className="mt-2 text-sm text-muted-foreground">
          Zaloguj się kontem Google, aby kontynuować.
        </p>
        {sessionExpired && (
          <p role="alert" className="mt-2 text-sm text-destructive">
            Sesja wygasła. Zaloguj się ponownie.
          </p>
        )}
      </div>

      <GoogleLogin
        onSuccess={(response) => {
          if (response.credential) login(response.credential).catch(loginFailed);
        }}
        onError={() => loginFailed()}
        theme="filled_black"
        shape="pill"
        text="signin_with"
      />
    </div>
  );
}
