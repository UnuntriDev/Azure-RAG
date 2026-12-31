/**
 * Google OAuth2 authentication.
 *
 * Auth is enabled only when NEXT_PUBLIC_GOOGLE_CLIENT_ID is set.
 * Without it the app runs unauthenticated (local dev).
 *
 * The session is an HttpOnly cookie set by the backend, so scripts cannot read it.
 */

import { API_URL, request } from "@/lib/api";

const clientId = process.env.NEXT_PUBLIC_GOOGLE_CLIENT_ID ?? "";

export const AUTH_ENABLED = Boolean(clientId);
export const googleClientId = clientId;

export interface UserInfo {
  sub: string;
  name: string;
  email: string;
  picture: string;
}

export function loginWithGoogle(idToken: string): Promise<UserInfo> {
  return request("/api/auth/login", {
    method: "POST",
    body: JSON.stringify({ id_token: idToken }),
  });
}

export async function logoutSession(): Promise<void> {
  await fetch(`${API_URL}/api/auth/logout`, {
    method: "POST",
    credentials: "include",
  });
}

export async function fetchMe(): Promise<UserInfo | null> {
  if (!AUTH_ENABLED) return null;
  const res = await fetch(`${API_URL}/api/auth/me`, {
    credentials: "include",
  });
  if (!res.ok) return null;
  return (await res.json()) as UserInfo;
}
