/**
 * Server-side session helpers backed by the api's JWT cookie (`omnia_session`).
 *
 * Keeps the original module name so existing imports (`@/lib/auth-mock`) stay
 * stable, but the implementation now talks to the real backend instead of the
 * dev-time mock.
 */

import { cookies } from "next/headers";

export const AUTH_COOKIE = "omnia_session";

export type SessionUser = {
  id: string;
  email: string;
  isAnon: boolean;
  emailVerifiedAt: string | null;
  phoneVerifiedAt: string | null;
  phoneVerificationRequired: boolean;
  registrationVerificationReason: "phone_verification_required" | "email_verification_required" | null;
  status: string;
  canChooseGenerationEngine?: boolean;
};

/** Same order and empty-value rule as `lib/api/server.ts:apiBaseUrl`. */
function apiBaseUrl(): string {
  return (
    process.env.INTERNAL_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000"
  );
}

/** Read the JWT cookie and resolve the user via /api/auth/me. */
export async function getSession(): Promise<SessionUser | null> {
  // Dev mock mode (NEXT_PUBLIC_USE_MOCKS !== "false"): there is no backend to
  // validate against, so hand back a demo user and let the workspace render
  // against the in-memory mock API. Prod builds with NEXT_PUBLIC_USE_MOCKS
  // ="false" (see deploy/full/docker-compose.yml), so this branch is dead there.
  if (process.env.NEXT_PUBLIC_USE_MOCKS !== "false") {
    return {
      id: "u-demo",
      email: "demo@omnia.ai",
      isAnon: false,
      emailVerifiedAt: new Date().toISOString(),
      phoneVerifiedAt: new Date().toISOString(),
      phoneVerificationRequired: false,
      registrationVerificationReason: null,
      status: "active",
    };
  }

  const c = await cookies();
  const token = c.get(AUTH_COOKIE)?.value;
  if (!token) return null;

  try {
    const r = await fetch(`${apiBaseUrl()}/api/auth/me`, {
      method: "GET",
      headers: { Cookie: `${AUTH_COOKIE}=${token}` },
      cache: "no-store",
    });
    if (!r.ok) return null;
    const user = (await r.json()) as {
      id: string;
      email: string | null;
      is_anon?: boolean;
      email_verified_at?: string | null;
      phone_verified_at?: string | null;
      phone_e164?: string | null;
      phone_verification_required?: boolean;
      registration_verification_reason?: SessionUser["registrationVerificationReason"];
      status?: string;
      can_choose_generation_engine?: boolean;
    };
    return {
      id: user.id,
      email: user.email ?? "",
      isAnon: user.is_anon ?? false,
      emailVerifiedAt: user.email_verified_at ?? null,
      phoneVerifiedAt: user.phone_verified_at ?? null,
      phoneVerificationRequired: user.phone_verification_required ?? false,
      registrationVerificationReason: user.registration_verification_reason !== undefined
        ? user.registration_verification_reason
        : user.phone_verification_required
          ? "phone_verification_required"
          : (user.phone_e164 && user.phone_verified_at) || user.email_verified_at
            ? null
            : "email_verification_required",
      status: user.status ?? "active",
      canChooseGenerationEngine: user.can_choose_generation_engine === true,
    };
  } catch {
    return null;
  }
}

type ServerMaxAccess = { can_create_project: boolean; manual_studio_access?: boolean };

export async function getMaxAccessServer(): Promise<ServerMaxAccess | null> {
  if (process.env.NEXT_PUBLIC_USE_MOCKS !== "false") {
    return { can_create_project: true };
  }
  const c = await cookies();
  const token = c.get(AUTH_COOKIE)?.value;
  if (!token) return null;
  try {
    const response = await fetch(`${apiBaseUrl()}/api/max/account/access`, {
      headers: { Cookie: `${AUTH_COOKIE}=${token}` },
      cache: "no-store",
    });
    if (!response.ok) return null;
    return (await response.json()) as ServerMaxAccess;
  } catch {
    return null;
  }
}

export async function getMaxAdminAccessServer(): Promise<boolean> {
  if (process.env.NEXT_PUBLIC_USE_MOCKS !== "false") return true;
  const c = await cookies();
  const token = c.get(AUTH_COOKIE)?.value;
  if (!token) return false;
  try {
    const response = await fetch(
      `${apiBaseUrl()}/api/admin/access`,
      {
        headers: { Cookie: `${AUTH_COOKIE}=${token}` },
        cache: "no-store",
      },
    );
    return response.ok;
  } catch {
    return false;
  }
}

/**
 * Legacy stub kept for backwards compatibility; the real cookie is set by the
 * api response in actions.ts (`callAuth`). Calling this is a no-op in the
 * production flow but harmless if some test fixture still does.
 */
export async function setSession(_user: SessionUser): Promise<void> {
  // intentionally empty
}

export async function clearSession(): Promise<void> {
  const c = await cookies();
  c.delete(AUTH_COOKIE);
}

export function validateCredentials(
  email: string,
  password: string,
): string | null {
  if (!email || !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
    return "Введите корректный email";
  }
  if (password.length < 8) {
    return "Пароль не короче 8 символов";
  }
  if (!/\d/.test(password)) {
    return "Пароль должен содержать хотя бы одну цифру";
  }
  return null;
}
