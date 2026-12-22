import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { MaxBackgroundWork } from "./MaxBackgroundWork";
import { MaxCustomerLink } from "./MaxCustomerLink";
import { OverviewRows } from "./MaxOwnerOverview";
import { MaxSectionCopy } from "./MaxSectionCopy";
import type { ModuleProject } from "@/lib/api/max-module-projects";

const project: ModuleProject = { id: "shop", name: "СТО", state: "ready", snapshot_id: "a",
  composition: { preset: "retail", modules: ["catalog", "booking"], integrations: [] } };
const client = new QueryClient();
const host = document.createElement("div");
let root: ReturnType<typeof createRoot>;
function setup() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  root = createRoot(host);
}
afterEach(async () => {
  await act(async () => root.unmount());
  client.clear();
});

it("offers only customer launch links, never the deployment address or team invites", async () => {
  setup();
  for (const url of ["https://example.org", "https://max.ru/test?startapp=team_123"]) {
    await act(async () => root.render(<MaxCustomerLink url={url} />));
    expect(host.innerHTML).toBe("");
  }
  const url = "https://max.ru/test?startapp";
  await act(async () => root.render(<MaxCustomerLink url={url} />));
  await act(async () => {
    const details = host.querySelector("details")!;
    details.open = true;
    details.dispatchEvent(new Event("toggle"));
  });
  expect(host.querySelector("input")?.value).toBe(url);
  expect(host.querySelector("svg")).toBeTruthy();
});

it("renames only the chosen role and section without losing appearance or other roles", async () => {
  setup();
  const preview = vi.fn();
  const design = { roles: { customer: { screens: { booking: { title: "Визит", layout: "cards" as const } } },
    staff: { home_title: "Смена" } } };
  await act(async () => root.render(<MaxSectionCopy project={project} role="customer" roleName="Клиент"
    design={design} section="booking" disabled={false} preview={preview} />));
  await act(async () => {
    const details = host.querySelector("details")!;
    details.open = true;
    details.dispatchEvent(new Event("toggle"));
  });
  await act(async () => {
    host.querySelector<HTMLInputElement>('[name="nav_label"]')!.value = "Запись на СТО";
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
  expect(preview.mock.calls[0][0].roles.customer.screens.booking).toEqual({
    title: "Визит", layout: "cards", nav_label: "Запись на СТО" });
  expect(preview.mock.calls[0][0].roles.staff).toBe(design.roles.staff);
  expect(design.roles.customer.screens.booking).not.toHaveProperty("nav_label");
});

it("returns to the correct editor only for this project's pending decision", async () => {
  setup();
  client.setQueryData(["max-module-interface-update", "other"], { state: "ready" });
  client.setQueryData(["max-module-update", project.id], { state: "ready", can_apply: true });
  const render = (inModules: boolean) => act(async () => root.render(<QueryClientProvider client={client}>
    <MaxBackgroundWork record={project} inEditor={false} inModules={inModules} />
  </QueryClientProvider>));
  await render(false);
  expect(host.querySelectorAll("a")).toHaveLength(1);
  expect(host.querySelector("a")?.href).toContain("view=modules");
  await render(true);
  expect(host.textContent).toBe("");
});

it("shows only installed modules and distinguishes an empty schedule from unavailable data", async () => {
  setup();
  await act(async () => root.render(<OverviewRows data={{
    orders: { submitted: 3, ready: 1 }, catalog: null, resources: [], bookings: [
      { service: "ТО", specialist: "Мастер", starts: "21.12.2026 14:00", zone: "Europe/Moscow" },
    ],
  }} />));
  expect(host.textContent).toContain("Новые · 3");
  expect(host.textContent).not.toContain("Каталог");
  expect(host.textContent).toContain("Мастер · ТО");
  expect(host.textContent).toContain("Бронирований нет");
});
