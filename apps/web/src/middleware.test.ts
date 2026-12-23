import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";

import { config, middleware } from "./middleware";

vi.mock("@/lib/max-staff-path", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/max-staff-path")>(),
  maxStaffEnabled: true,
}));

const originalMocksValue = process.env.NEXT_PUBLIC_USE_MOCKS;

function request(path: string, withSession = false, method = "GET") {
  return new NextRequest(`https://constructor.lead-generator.ru${path}`, {
    method,
    headers: withSession
      ? { cookie: "omnia_session=expired-or-invalid-token" }
      : undefined,
  });
}

describe("auth middleware", () => {
  beforeEach(() => {
    process.env.NEXT_PUBLIC_USE_MOCKS = "false";
  });

  afterEach(() => {
    if (originalMocksValue === undefined) {
      delete process.env.NEXT_PUBLIC_USE_MOCKS;
    } else {
      process.env.NEXT_PUBLIC_USE_MOCKS = originalMocksValue;
    }
  });

  it.each(["modules", "modules/draft", "modules/preview", "templates", "new", "test-project", "test-project/catalog", "test-project/publish"])(
    "sends retired builder path %s to the app list without forwarding parameters",
    section => {
      const response = middleware(request("/max/" + section + "?draft=old", true));
      expect(response.status).toBe(307);
      expect(new URL(response.headers.get("location")!).href).toBe("https://constructor.lead-generator.ru/max");
      expect(response.headers.get("cache-control")).toBe("no-store");
    },
  );

  it.each(["/max", "/max/studio?editor=1234567890abcdef", "/max/onboarding", "/max/test-project/preview", "/max/booking-team"])(
    "keeps active page %s available",
    path => expect(middleware(request(path, true)).headers.get("location")).toBeNull(),
  );

  it("matches the signed-out home destination used by logout redirects", () => {
    expect(config.matcher).toContain("/");
  });

  it.each([undefined, "omnia_session="])(
    "clears only cache on an anonymous home GET with cookie %s",
    (cookie) => {
      const req = new NextRequest("https://constructor.lead-generator.ru/?_rsc=logout", {
        headers: { rsc: "1", ...(cookie === undefined ? {} : { cookie }) },
      });
      const response = middleware(req);

      expect(response.headers.get("clear-site-data")).toBe('"cache"');
      expect(response.headers.get("cache-control")).toBe("no-store");
      expect(response.headers.get("set-cookie")).toBeNull();
      expect(response.headers.get("location")).toBeNull();
      expect(response.headers.get("x-middleware-request-x-omnia-return-to")).toBeNull();
    },
  );

  it.each([true, false])("preserves a home response for session-present=%s POST", (withSession) => {
    const response = middleware(request("/", withSession, "POST"));

    expect(response.headers.get("clear-site-data")).toBeNull();
    expect(response.headers.get("cache-control")).toBeNull();
    expect(response.headers.get("x-middleware-request-x-omnia-return-to")).toBeNull();
  });

  it("preserves an authenticated home GET", () => {
    const response = middleware(request("/", true));

    expect(response.headers.get("clear-site-data")).toBeNull();
    expect(response.headers.get("cache-control")).toBeNull();
    expect(response.headers.get("x-middleware-request-x-omnia-return-to")).toBeNull();
  });

  it("keeps login reachable when an expired session cookie is present", () => {
    const response = middleware(request("/login?next=/max", true));

    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-next")).toBe("1");
  });

  it.each(["GET", "POST"])("clears only old browser cache on login %s", (method) => {
    const req = request("/login?next=/account", true, method);
    const response = middleware(req);

    expect(response.headers.get("clear-site-data")).toBe('"cache"');
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("set-cookie")).toBeNull();
    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-request-x-omnia-return-to")).toBe(
      "/login?next=/account",
    );
    expect(req.cookies.get("omnia_session")?.value).toBe("expired-or-invalid-token");
  });

  it.each(["/register", "/max/start", "/account"])(
    "keeps other auth and account response cache policies unchanged for %s",
    (path) => {
      const response = middleware(request(path, true));

      expect(response.headers.get("clear-site-data")).toBeNull();
      expect(response.headers.get("cache-control")).toBeNull();
      expect(response.headers.get("set-cookie")).toBeNull();
    },
  );

  it("keeps register reachable when an expired session cookie is present", () => {
    const response = middleware(request("/register", true));

    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-next")).toBe("1");
  });

  it("keeps the MAX quick start public without a session", () => {
    const response = middleware(request("/max/start"));

    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("x-middleware-next")).toBe("1");
  });

  it("keeps the invitation landing public and private to the current navigation", () => {
    const response = middleware(request("/max/staff/join"));
    expect(response.headers.get("location")).toBeNull();
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(response.headers.get("cache-control")).toBe("no-store");
  });

  it("keeps invitation and auth on the same canonical origin", () => {
    vi.stubEnv("PUBLIC_ORIGIN", "https://canonical.example.test");
    try {
      const response = middleware(request("/max/staff/join?token=discard"));
      expect(response.headers.get("location")).toBe("https://canonical.example.test/max/staff/join");
      expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    } finally { vi.unstubAllEnvs(); }
  });

  it.each(["/max/staff", "/max/staff/00000000-0000-4000-8000-000000000001"])(
    "preserves the staff destination when directing an existing employee to login (%s)", path => {
      const response = middleware(request(`${path}?token=discard`));
      const destination = new URL(response.headers.get("location")!);
      expect(destination.pathname).toBe("/login");
      expect(destination.searchParams.get("next")).toBe(path);
    },
  );

  it("routes a signed-out monitoring visitor to the dedicated entry", () => {
    const response = middleware(request("/admin/max/monitoring"));
    expect(new URL(response.headers.get("location")!).pathname).toBe("/monitoring/login");
    expect(middleware(request("/monitoring/login")).headers.get("location")).toBeNull();
  });

  it("allows only the exact product metrics entry without the ordinary account cookie", () => {
    const entry = middleware(request("/admin/product-metrics"));
    expect(entry.headers.get("location")).toBeNull();
    expect(entry.headers.get("cache-control")).toBe("private, no-store");
    for (const route of ["/admin/product-metrics/private", "/admin/product-metrics-other", "/admin/max"]) {
      expect(new URL(middleware(request(route)).headers.get("location")!).pathname).toBe("/login");
    }
  });

  it("accepts the monitoring cookie at the dashboard boundary only", () => {
    const withViewer = (path: string) => new NextRequest(
      `https://constructor.lead-generator.ru${path}`,
      { headers: { cookie: "__Host-yleum_monitoring=fixture" } },
    );
    expect(middleware(withViewer("/admin/max/monitoring")).headers.get("x-middleware-next")).toBe("1");
    const ordinary = middleware(withViewer("/admin/max")).headers.get("location");
    expect(new URL(ordinary!).pathname).toBe("/login");
  });

  it("still sends unauthenticated protected routes to login", () => {
    const response = middleware(request("/billing/transactions?filter=recent"));

    expect(response.status).toBe(307);
    expect(response.headers.get("location")).toBe(
      "https://constructor.lead-generator.ru/login?next=%2Fbilling%2Ftransactions%3Ffilter%3Drecent",
    );
  });
});
