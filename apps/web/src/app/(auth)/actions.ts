"use server";

import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { safeReturnPath } from "@/lib/auth-return";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import type { AuthFormState } from "@/lib/auth-action-recovery";
import { oauthTicketBinding } from "@/lib/oauth-browser-binding-server";
import { publicOrigin } from "@/lib/public-origin";
import { existingPasswordError, newPasswordError } from "@/lib/password-policy";

import {
  sanitizeReferrerProjectId,
  sanitizeSignupSource,
} from "@/lib/signup-provenance";

type FormState = AuthFormState;

const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const COOKIE_NAME = "omnia_session";
/** Where a sign-in without an explicit destination lands: the Yleum cabinet,
 * which itself routes an unverified account to onboarding. */
const DEFAULT_LANDING = "/max";

function validateCredentials(email: string, password: string, purpose: "login" | "new"): string | null {
  if (!email || !EMAIL_RE.test(email)) return "Введите корректный email";
  if (purpose === "new") return newPasswordError(password);
  // Existing credentials retain their original length/composition. New-password
  // rules must never lock someone out of an account they already own.
  return existingPasswordError(password);
}

/**
 * Internal-network base URL for server-side calls (avoids the public nginx hop).
 * Falls back to the public URL if INTERNAL_API_URL is not set — or is EMPTY
 * (`||`, not `??`): Node cannot fetch the relative URL an empty base produces.
 */
function apiBaseUrl(): string {
  return (
    process.env.INTERNAL_API_URL ||
    process.env.NEXT_PUBLIC_API_URL ||
    "http://localhost:8000"
  );
}

/**
 * Parent domain for the session cookie (e.g. ".example.ru" to share it across
 * subdomains); unset = host-only cookie, which is what dev needs — browsers
 * reject an explicit ".localhost".
 *
 * Deliberately a NON-public name: Next inlines every NEXT_PUBLIC_* that exists
 * at build time, so a future build arg would silently freeze one domain into
 * the image. The old public name is still honoured so an existing environment
 * keeps working.
 */
function sessionCookieDomain(): string | undefined {
  return (
    process.env.COOKIE_DOMAIN ||
    process.env.NEXT_PUBLIC_COOKIE_DOMAIN ||
    undefined
  );
}

/** Same safety rules as middleware.ts:safeNext — only same-origin paths. */
function safeNext(raw: FormDataEntryValue | null): string | null {
  return safeReturnPath(raw);
}

/**
 * Call the api auth endpoint, forward the JWT cookie it sets to the browser via
 * Next.js cookies(). The api response's `Set-Cookie` is consumed by node-fetch
 * — we extract the token value from it and re-emit through the framework so the
 * browser actually receives it.
 */
async function callAuth(
  endpoint: "login" | "register" | "oauth/complete",
  body: Record<string, unknown>,
): Promise<string | null> {
  const url = `${apiBaseUrl()}/api/auth/${endpoint}`;
  const cookieStore = await cookies();
  const existingSession = endpoint === "login" ? cookieStore.get(COOKIE_NAME)?.value : undefined;
  const binding = endpoint === "oauth/complete" && typeof body.ticket === "string"
    ? oauthTicketBinding(body.ticket, cookieStore) : null;
  if (endpoint === "oauth/complete" && !binding) {
    return "Ссылка на подтверждение устарела. Войдите через провайдера ещё раз";
  }
  const browserHeaders = await headers();
  const userAgent = browserHeaders.get("user-agent");
  // The edge overwrites X-Real-IP. Do not relay the client's X-Forwarded-For chain.
  const clientIp = browserHeaders.get("x-real-ip");
  let response: Response;
  try {
    response = await fetch(url, {
      method: "POST",
      ...(endpoint === "login" && isMaxOpenCodeDemo() ? { signal: AbortSignal.timeout(20_000) } : {}),
      headers: {
        "Content-Type": "application/json",
        Origin: publicOrigin(),
        ...(existingSession ? { Cookie: `${COOKIE_NAME}=${existingSession}` } : {}),
        ...(binding ? { Cookie: `${binding.name}=${binding.value}` } : {}),
        ...(userAgent ? { "User-Agent": userAgent } : {}),
        ...(clientIp ? { "X-Forwarded-For": clientIp } : {}),
      },
      body: JSON.stringify(body),
      cache: "no-store",
    });
  } catch (e) {
    return `Сервер временно недоступен (${(e as Error).message})`;
  }

  if (!response.ok) {
    let message = `Ошибка авторизации (HTTP ${response.status})`;
    try {
      const body = (await response.json()) as { error?: { message?: string; code?: string } };
      if (body?.error?.message) message = body.error.message;
      if (body?.error?.code === "conflict") message = "Email уже зарегистрирован";
      if (body?.error?.code === "unauthorized") message = "Неверный email или пароль";
    } catch {
      // ignore body parse failure
    }
    return message;
  }

  // Extract `omnia_session=...` from Set-Cookie. Try the spec method first;
  // fall back to the raw header (the spec method is only Node 19.7+ and some
  // proxied fetches strip it). Always log what we see so a misfire is visible
  // in `docker logs omnia-prod-web`.
  const headersAny = response.headers as Headers & { getSetCookie?: () => string[] };
  const fromMethod = typeof headersAny.getSetCookie === "function"
    ? headersAny.getSetCookie()
    : [];
  const fromRaw = response.headers.get("set-cookie");

  // raw header may join multiple cookies with `, ` — splitting naively is unsafe,
  // but for our case we only need the FIRST `omnia_session=...; ...` segment.
  const candidates: string[] = [...fromMethod];
  if (fromRaw) candidates.push(fromRaw);

  let token: string | null = null;
  for (const raw of candidates) {
    const idx = raw.indexOf(`${COOKIE_NAME}=`);
    if (idx === -1) continue;
    const after = raw.slice(idx + COOKIE_NAME.length + 1);
    const end = after.search(/[;,\s]/);
    token = end === -1 ? after : after.slice(0, end);
    break;
  }

  console.log("[auth] api %s OK; set-cookie methods=%d raw=%s tokenFound=%s",
    endpoint, fromMethod.length, fromRaw ? "yes" : "no", token ? "yes" : "no");

  if (!token) {
    return "Не удалось установить сессию (cookie не получен от api)";
  }

  cookieStore.set({
    name: COOKIE_NAME,
    value: token,
    httpOnly: true,
    secure: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 24 * 7,
    // Set COOKIE_DOMAIN (e.g. ".omniadevelop.ru") in the prod env so the session
    // cookie is visible on landing.* (marketing) and app.* (constructor). In dev,
    // leave it unset — browsers reject explicit ".localhost" and the request
    // host is used.
    domain: sessionCookieDomain(),
  });
  if (binding) {
    cookieStore.set({ name: binding.name, value: "", maxAge: 0, path: "/",
      secure: binding.secure, httpOnly: true, sameSite: "lax" });
  }
  return null;
}

export async function loginAction(
  _prev: FormState,
  formData: FormData,
): Promise<FormState> {
  const email = String(formData.get("email") ?? "").trim();
  const password = String(formData.get("password") ?? "");
  const validationError = validateCredentials(email, password, "login");
  if (validationError) return { error: validationError };

  const error = await callAuth("login", { email, password });
  if (error) return { error };
  redirect(safeNext(formData.get("next")) ?? DEFAULT_LANDING);
}

export async function registerAction(
  _prev: FormState,
  formData: FormData,
): Promise<FormState> {
  const email = String(formData.get("email") ?? "").trim();
  const password = String(formData.get("password") ?? "");
  const confirm = String(formData.get("confirm") ?? "");

  const validationError = validateCredentials(email, password, "new");
  if (validationError) return { error: validationError };
  if (password !== confirm) return { error: "Пароли не совпадают" };

  // V4.2b return-edge: forward viral-funnel provenance when (and only when) the
  // URL carried a valid source/ref. Anything malformed is sanitized away so a
  // junk query param can never turn a good signup into a 422 — it just records
  // as organic (NULL provenance).
  const source = sanitizeSignupSource(formData.get("source"));
  const referrerProjectId = sanitizeReferrerProjectId(
    formData.get("referrer_project_id"),
  );
  const provenance: Record<string, unknown> = {};
  if (source) provenance.source = source;
  if (referrerProjectId) provenance.referrer_project_id = referrerProjectId;

  const error = await callAuth("register", { email, password, ...provenance });
  if (error) return { error };
  redirect(safeNext(formData.get("next")) ?? DEFAULT_LANDING);
}

export async function maxRegisterAction(
  _prev: FormState,
  formData: FormData,
): Promise<FormState> {
  const email = String(formData.get("email") ?? "").trim();
  const phone = String(formData.get("phone") ?? "").trim();
  const password = String(formData.get("password") ?? "");
  const confirm = String(formData.get("confirm") ?? "");
  const validationError = validateCredentials(email, password, "new");
  if (validationError) return { error: validationError };
  if (!phone) return { error: "Введите телефон с кодом страны" };
  if (password !== confirm) return { error: "Пароли не совпадают" };
  if (
    formData.get("terms_accepted") !== "on" ||
    formData.get("privacy_accepted") !== "on" ||
    formData.get("personal_data_accepted") !== "on"
  ) {
    return { error: "Подтвердите обязательные условия" };
  }

  const error = await callAuth("register", {
    email,
    phone,
    password,
    product: "max",
    terms_accepted: true,
    privacy_accepted: true,
    personal_data_accepted: true,
    marketing_accepted: formData.get("marketing_accepted") === "on",
    document_version:
      process.env.NEXT_PUBLIC_LEGAL_DOCUMENT_VERSION || "2026-10-27",
  });
  if (error) return { error };
  return { error: null, registered: { phone, email, next: safeNext(formData.get("next")) ?? DEFAULT_LANDING } };
}

/**
 * Вход через VK ID / Яндекс ID для нового человека: callback api выдал
 * одноразовый билет, аккаунт создаётся только здесь — после тех же трёх
 * согласий, что и при обычной регистрации Yleum. Cookie-сессия
 * переносится в браузер так же, как при входе по паролю.
 */
export async function oauthCompleteAction(
  _prev: FormState,
  formData: FormData,
): Promise<FormState> {
  const ticket = String(formData.get("ticket") ?? "").trim();
  if (!ticket) {
    return { error: "Ссылка на подтверждение устарела. Войдите через провайдера ещё раз" };
  }
  if (
    formData.get("terms_accepted") !== "on" ||
    formData.get("privacy_accepted") !== "on" ||
    formData.get("personal_data_accepted") !== "on"
  ) {
    return { error: "Подтвердите обязательные условия" };
  }
  const documentVersion = String(formData.get("document_version") ?? "").trim();
  const error = await callAuth("oauth/complete", {
    ticket,
    terms_accepted: true,
    privacy_accepted: true,
    personal_data_accepted: true,
    marketing_accepted: formData.get("marketing_accepted") === "on",
    document_version:
      documentVersion || process.env.NEXT_PUBLIC_LEGAL_DOCUMENT_VERSION || "2026-10-27",
  });
  if (error) return { error };
  redirect(safeNext(formData.get("next")) ?? DEFAULT_LANDING);
}

export async function logoutAction() {
  const url = `${apiBaseUrl()}/api/auth/logout`;
  try {
    const cookieStore = await cookies();
    const session = cookieStore.get(COOKIE_NAME)?.value;
    if (session) {
      await fetch(url, {
        method: "POST",
        headers: { Cookie: `${COOKIE_NAME}=${session}`, Origin: publicOrigin() },
        cache: "no-store",
      }).catch(() => undefined);
    }
    // Must clear with the same domain we set it under, otherwise the
    // parent-domain cookie survives and /api/auth/me would still succeed.
    cookieStore.set({
      name: COOKIE_NAME,
      value: "",
      path: "/",
      maxAge: 0,
      domain: sessionCookieDomain(),
    });
  } catch {
    // best-effort
  }
  redirect("/");
}
