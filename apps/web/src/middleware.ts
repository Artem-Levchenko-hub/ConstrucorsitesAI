import { NextResponse, type NextRequest } from "next/server";
import { MONITORING_COOKIE, MONITORING_DASHBOARD_PATH, MONITORING_LOGIN_PATH } from "@/lib/monitoring-access";
import { isMaxOwnerPreviewPath } from "@/lib/max-owner-preview-path";
import { isMaxStaffJoinPath, MAX_STAFF_DISABLED_REDIRECT, MAX_STAFF_PATH, maxStaffEnabled, maxStaffReturnPath } from "@/lib/max-staff-path";

// Real api JWT cookie (api/auth sets this; middleware just checks presence —
// the layout calls /api/auth/me to validate the token).
const AUTH_COOKIE = "omnia_session";

function canonicalPublicUrl(): URL | null {
  const raw = process.env.PUBLIC_ORIGIN?.trim();
  if (!raw) return null;
  try {
    const url = new URL(raw);
    return ["http:", "https:"].includes(url.protocol) && !url.username && !url.password ? url : null;
  } catch {
    return null;
  }
}

/** Host-only OAuth proofs must start and finish on the configured browser origin. */
function canonicalAuthNavigation(req: NextRequest): NextResponse | null {
  if (req.method !== "GET" && req.method !== "HEAD") return null;
  const canonical = canonicalPublicUrl();
  if (!canonical) return null;
  // Standalone Next exposes its internal listen URL here (0.0.0.0:3000).
  // The edge preserves Host; redirect destinations still come only from config.
  const browserHost = (req.headers.get("host") || req.nextUrl.host).toLowerCase();
  if (canonical.host.toLowerCase() === browserHost) return null;
  const query = isMaxStaffJoinPath(req.nextUrl.pathname) ? "" : req.nextUrl.search;
  const destination = new URL(`${req.nextUrl.pathname}${query}`, canonical.origin);
  const response = NextResponse.redirect(destination);
  response.headers.set("Cache-Control", "no-store");
  response.headers.set("Referrer-Policy", "no-referrer");
  if (req.nextUrl.pathname === "/login") response.headers.set("Clear-Site-Data", '"cache"');
  return response;
}

export function middleware(req: NextRequest) {
  const path = req.nextUrl.pathname;
  // The page contains its own password form. Its API authenticates every data read.
  if (path === "/admin/product-metrics") {
    const response = NextResponse.next();
    response.headers.set("Cache-Control", "private, no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
    return response;
  }
  if (!maxStaffEnabled && (path === MAX_STAFF_PATH || path.startsWith(`${MAX_STAFF_PATH}/`))) {
    const status = req.method === "GET" || req.method === "HEAD" ? 307 : 303;
    const response = NextResponse.redirect(new URL(MAX_STAFF_DISABLED_REDIRECT, canonicalPublicUrl() ?? req.url), status);
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
    return response;
  }

  // Dev mock mode (NEXT_PUBLIC_USE_MOCKS !== "false"): no backend exists to set
  // the auth cookie, so let every route through — the layout's getSession()
  // returns a demo user in this mode. Prod builds with NEXT_PUBLIC_USE_MOCKS
  // ="false", so this guard is inert there.
  if (process.env.NEXT_PUBLIC_USE_MOCKS !== "false") {
    return NextResponse.next();
  }

  const session = req.cookies.get(AUTH_COOKIE);
  const isGeneralAuthRoute = path === "/login" || path === "/register";
  if (isGeneralAuthRoute || path === MONITORING_LOGIN_PATH || path === "/max/register" || path === "/oauth/complete" || isMaxStaffJoinPath(path)) {
    const canonicalResponse = canonicalAuthNavigation(req);
    if (canonicalResponse) return canonicalResponse;
  }
  if (path === "/") {
    const response = NextResponse.next();
    if (req.method === "GET" && !session?.value) {
      // Logout streams an anonymous home RSC response into the action reply.
      // Clear legacy image caches immediately, including signed-out landings.
      response.headers.set("Clear-Site-Data", '"cache"');
      response.headers.set("Cache-Control", "no-store");
    }
    return response;
  }

  const isPublicMaxRoute =
    path === "/max/product" ||
    path === "/max/guide" ||
    path === "/max/start" ||
    isMaxStaffJoinPath(path) ||
    path === "/max/register" ||
    path === "/max/verify-email";

  // Never redirect away from /login or /register based on cookie presence
  // alone. Middleware cannot validate the JWT, so a stale omnia_session used
  // to create an infinite loop:
  //   /login -> /max -> app layout rejects JWT -> /login -> ...
  // Auth pages must remain reachable so the user can replace an expired
  // session by signing in again.

  const isProtectedRoute =
    path === "/account" || path.startsWith("/account/") ||
    path === "/billing" || path.startsWith("/billing/") ||
    path.startsWith("/admin") ||
    path === "/max" ||
    path.startsWith("/max/");

  const isMonitoringDashboard = path === MONITORING_DASHBOARD_PATH;
  const monitoringSession = isMonitoringDashboard && req.cookies.has(MONITORING_COOKIE);
  if (!session && !monitoringSession && !isGeneralAuthRoute && !isPublicMaxRoute && isProtectedRoute) {
    if (isMonitoringDashboard) {
      const url = req.nextUrl.clone();
      url.pathname = MONITORING_LOGIN_PATH;
      url.search = "";
      return NextResponse.redirect(url);
    }
    const url = req.nextUrl.clone();
    const staffReturn = maxStaffReturnPath(path);
    url.pathname = path.startsWith("/max") && !isMaxOwnerPreviewPath(path) && !staffReturn ? "/max/register" : "/login";
    // Preserve where the user actually wanted to land — including any
    // query string, since /projects?filter=… should round-trip too.
    const target = staffReturn ?? `${path}${req.nextUrl.search}`;
    url.search = "";
    url.searchParams.set("next", target);
    return NextResponse.redirect(url);
  }

  const callback = /^\/max\/([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})\/integrations$/i.exec(path);
  if (callback && req.method === "GET" && req.cookies.get("studio_return")?.value === "1") {
    const outcomes = req.nextUrl.searchParams.getAll("oauth");
    if (outcomes.length === 1 && /^(connected|cancelled|error|conflict|live_required|payment_history)$/.test(outcomes[0])) {
      const url = req.nextUrl.clone();
      url.pathname = "/max/studio/project/" + callback[1] + "/integrations";
      url.search = "?tab=services&oauth=" + outcomes[0];
      const response = NextResponse.redirect(url);
      response.cookies.set("studio_return", "", { path, maxAge: 0, secure: true, sameSite: "lax" });
      return response;
    }
  }

  // JWT validation happens in the layout; overwrite client input with the
  // actual destination so an expired cookie also preserves payment returns.
  const headers = new Headers(req.headers);
  headers.set("x-omnia-return-to", `${path}${req.nextUrl.search}`);
  const response = NextResponse.next({ request: { headers } });
  if (isMaxStaffJoinPath(path)) {
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
  }
  if (path === "/login") {
    // Clear legacy private-image caches before changing principals. Include
    // login POSTs: App Router may reuse the page without another network GET.
    response.headers.set("Clear-Site-Data", '"cache"');
    response.headers.set("Cache-Control", "no-store");
  }
  return response;
}

export const config = {
  matcher: ["/", "/account/:path*", "/billing/:path*", "/admin/:path*", "/max/:path*", "/login", "/register", "/oauth/complete", "/monitoring/login"],
};
