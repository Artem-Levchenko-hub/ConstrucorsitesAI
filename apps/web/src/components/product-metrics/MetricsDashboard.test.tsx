import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { ProductMetrics } from "@/lib/api/product-metrics";
import { MetricsDashboard } from "./MetricsDashboard";
import { Breakdown } from "./MetricsReport";

const demo: ProductMetrics = {
  days: 7, from_utc: "2026-12-01T00:00:00Z", until_utc: "2026-12-07T10:00:00Z",
  collection_started_at: "2026-12-01T12:00:00Z",
  totals: { views: 7, sessions: 3, clicks: 6, registrations: 4 },
  daily: [{ date: "2026-12-07", sessions: 3, views: 7, clicks: 6, registrations: 4 }],
  pages: [{ route: "pricing", views: 7, sessions: 3 }],
  actions: [{ route: "pricing", target: "choose_plan", clicks: 6 }],
  funnel: [{ stage: "landing_view", sessions: 3 }, { stage: "signup_open", sessions: 2 }, { stage: "signup_submit", sessions: 1 }],
  builder_funnel: [{stage:"builder_open",sessions:2},{stage:"publish_request",sessions:1}],
  registration_sources: [{ source: "guest_upgrade", registrations: 4 }],
};
const json = (body: unknown, status = 200) => Response.json(body, { status });
const emptyResponse = () => new Response(null, { status: 204 });
const fetcher = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.stubGlobal("fetch", fetcher.mockReset());
  host = document.createElement("div"); document.body.append(host); root = createRoot(host);
});
afterEach(async () => { await act(async () => root.unmount()); host.remove(); vi.unstubAllGlobals(); });
const render = () => act(async () => root.render(<MetricsDashboard/>));
const locate = (label: string) => [...host.querySelectorAll("button")].find(el => el.textContent === label || el.ariaLabel === label)!;
const click = (label: string) => act(async () => locate(label).click());
const authOK = () => json({ authenticated: true });

it("shows individual plan and FAQ counts and sums legacy and new plan clicks once", async () => {
  const sample = { ...demo, actions: [
    {route:"pricing",target:"choose_plan",clicks:6}, {route:"landing",target:"plan_free",clicks:1},
    {route:"billing",target:"plan_pro",clicks:2}, {route:"pricing",target:"plan_business",clicks:3},
    {route:"landing",target:"faq_open_free",clicks:4}, {route:"landing",target:"faq_close_free",clicks:3},
  ] };
  await act(async () => root.render(<Breakdown data={sample} />));
  const rows = [...host.querySelectorAll("tbody tr")].map(row=>[...row.querySelectorAll("td")].map(c=>c.textContent));
  expect(rows).toContainEqual(["Выбрать тариф Pro","Оплата","2"]);
  expect(rows).toContainEqual(["Раскрыть ответ о бесплатном тарифе","Главная","4"]);
  expect(rows).toContainEqual(["Свернуть ответ о бесплатном тарифе","Главная","3"]);
  expect(rows).toContainEqual(["Выбор тарифа","12"]);
});

it("requests no private data before authentication and sends the password only in the login body", async () => {
  fetcher.mockResolvedValueOnce(json({}, 401));
  await render();
  expect(host.querySelector('input[type="password"]')).toBeTruthy();
  expect(fetcher.mock.calls.map(([url]) => url)).toEqual(["/api/admin/product-metrics/session"]);
  const field = host.querySelector("input")!;
  field.value = "fixture-input-only";
  fetcher.mockResolvedValueOnce(emptyResponse()).mockResolvedValueOnce(authOK()).mockResolvedValueOnce(json(demo));
  await act(async () => host.querySelector("form")!.requestSubmit());
  expect(fetcher.mock.calls[1]).toMatchObject(["/api/admin/product-metrics/login", {method:"POST", credentials:"include", body:JSON.stringify({password:"fixture-input-only"})}]);
  expect(fetcher.mock.calls[3][0]).toBe("/api/admin/product-metrics/summary?days=7");
  for (const [, options] of fetcher.mock.calls) {
    expect(options).toMatchObject({mode:"same-origin", redirect:"error", referrerPolicy: options?.method === "POST" ? "strict-origin" : "no-referrer", cache:"no-store"});
  }
  expect(host.textContent).toContain("Из гостевого аккаунта");
  expect(host.textContent).toContain("Выбрать тариф");
  expect(host.textContent).not.toContain("fixture-input-only");
});
it("keeps a failed access check distinct from a login prompt and allows a retry", async () => {
  fetcher.mockResolvedValueOnce(json({}, 503));
  await render();
  expect(host.querySelector('input[type="password"]')).toBeNull();
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("проверить доступ");
  fetcher.mockResolvedValueOnce(json({}, 401));
  await click("Попробовать ещё раз");
  expect(host.querySelector("form")).toBeTruthy();
});
it("removes the previous period, never turns a failed fetch into zero, and handles expired access", async () => {
  fetcher.mockResolvedValueOnce(authOK()).mockResolvedValueOnce(json(demo));
  await render();
  fetcher.mockResolvedValueOnce(json({}, 503));
  await click("30 дней");
  expect(host.textContent).not.toContain("Созданные аккаунты");
  expect(host.querySelector('[role="alert"]')?.textContent).toContain("загрузить показатели");
  fetcher.mockResolvedValueOnce(json({}, 401));
  await click("Попробовать ещё раз");
  expect(host.textContent).toContain("Сеанс завершён");
  expect(host.querySelector("form")).toBeTruthy();
});
it("shows real zero totals, keeps server registrations separate and does not invent a conversion", async () => {
  const zeros = { sessions: 0, views: 0, clicks: 0, registrations: 0 };
  fetcher.mockResolvedValueOnce(authOK()).mockResolvedValueOnce(json({ ...demo, totals: zeros, pages: [], actions: [], daily: [], funnel: [], registration_sources: [] }));
  await render();
  expect(host.textContent).toContain("За этот период значений нет");
  expect(host.textContent).toContain("Регистраций за период пока нет");
  expect(host.textContent).toContain("посетителей без согласия");
  expect(host.textContent).not.toContain("NaN");
});
it("changes chart and shows the accessible daily table without additional requests", async () => {
  fetcher.mockResolvedValueOnce(authOK()).mockResolvedValueOnce(json(demo));
  await render();
  const button = [...host.querySelectorAll("button")].find(b => b.textContent?.startsWith("Регистрации"))!;
  await act(async () => button.click());
  expect(button.getAttribute("aria-pressed")).toBe("true");
  expect(host.querySelector("figure caption")?.textContent).toBe("Регистрации по дням UTC");
  await click("Сборка");
  expect(host.textContent).toContain("Нажали «Опубликовать»");
  expect(host.textContent).toContain("нажатие кнопки публикации");
  expect(fetcher).toHaveBeenCalledTimes(2);
});
it("hides private figures even on logout failure, then retries the same logout", async () => {
  fetcher.mockResolvedValueOnce(authOK()).mockResolvedValueOnce(json(demo));
  await render();
  fetcher.mockRejectedValueOnce(new Error("network"));
  await click("Выйти");
  expect(host.textContent).not.toContain("Созданные аккаунты");
  expect(host.textContent).toContain("Не удалось завершить сеанс на сервере");
  fetcher.mockResolvedValueOnce(emptyResponse());
  await click("Попробовать ещё раз");
  expect(fetcher.mock.calls.slice(-2).every(([url, opts]) => url.endsWith("/logout") && opts?.method === "POST" && opts.referrerPolicy === "strict-origin")).toBe(true);
  expect(host.querySelector("form")).toBeTruthy();
});
