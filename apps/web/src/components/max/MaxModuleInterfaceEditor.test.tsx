import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import {
  actOnModuleUpdate, getModuleCatalog, getModuleUpdate, moduleInterfaceQuery, moduleThemeQuery, prepareModuleInterface, suggestModuleInterface,
  type ModuleInterfaceDesign, type ModuleInterfaceState, type ModuleProject,
} from "@/lib/api/max-module-projects";
import { saveModuleInterfaceBrief } from "@/lib/max-composer";
import { designAllowanceQuery } from "@/lib/api/design-allowance";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";

vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  getModuleUpdate: vi.fn(),
  getModuleCatalog: vi.fn(),
  actOnModuleUpdate: vi.fn(),
  prepareModuleInterface: vi.fn(),
  suggestModuleInterface: vi.fn(),
}));

it("shows proposed navigation, then checks the draft before exposing apply", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", name: "Кафе", state: "ready", snapshot_id: "published-draft-snapshot",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking"], integrations: [] },
  };
  const design: ModuleInterfaceDesign = { roles: { customer: {
    navigation: ["cart", "catalog"], home_title: "Меню кофейни",
    screens: { catalog: { title: "Завтраки", layout: "cards" } },
  } } };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const allowance = { plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime" as const, resets_at: null };
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(allowance);
  client.setQueryData(designAllowanceQuery.queryKey, allowance);
  client.setQueryData(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: project.snapshot_id, design: { roles: {} }, editable: true,
  });
  client.setQueryData(["max-module-interface-update", project.id], null);
  vi.mocked(suggestModuleInterface).mockResolvedValueOnce(design);
  const prepare = vi.mocked(prepareModuleInterface);
  prepare.mockResolvedValueOnce({ id: "op", state: "ready", can_apply: true, can_cancel: true,
    report: { revision: 1 } } as Awaited<ReturnType<typeof prepareModuleInterface>>);
  const apply = vi.mocked(actOnModuleUpdate);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const button = (text: string) => [...host.querySelectorAll("button")].find(node => node.textContent === text);
  const brief = "Вынеси корзину ближе к главной";
  saveModuleInterfaceBrief(project.id, brief);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    const text = host.querySelector("textarea")!;
    expect(text.value).toBe(brief);
    expect(suggestModuleInterface).not.toHaveBeenCalled();
    expect(button("Предложить интерфейс")?.disabled).toBe(false);
    expect(host.textContent).toContain("ИИ-правок доступно 1 из 1");
    quota.mockResolvedValue({ ...allowance, remaining: 0, used: 1 });
    await act(async () => button("Предложить интерфейс")?.click());
    expect(suggestModuleInterface).toHaveBeenCalledExactlyOnceWith(project.id, {
      brief, expected_snapshot_id: project.snapshot_id, request_id: expect.any(String),
    });
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain("Меню кофейни"));
    });
    const candidate = host.querySelector('[aria-label="Предложение"] [aria-label="Нижнее меню"]');
    expect([...candidate!.querySelectorAll("li")].slice(0, 3).map(node => node.textContent)).toEqual([
      "Меню", "Корзина", "Столики",
    ]);
    expect(button("Применить интерфейс")).toBeUndefined();
    expect(host.textContent).toContain("ИИ-правок доступно 0 из 1");
    expect(button("Предложить другой вариант")?.disabled).toBe(true);
    expect(prepare).not.toHaveBeenCalled();
    await act(async () => button("Проверить сборку")?.click());
    await act(async () => {
      await vi.waitFor(() => expect(button("Применить интерфейс")).toBeDefined());
    });
    expect(prepare).toHaveBeenCalledWith(project.id, expect.objectContaining({
      design, expected_snapshot_id: project.snapshot_id,
    }));
    expect(apply).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    saveModuleInterfaceBrief(project.id, "");
    quota.mockRestore();
    sessionStorage.clear();
  }
});

it("compares the same real menu on both screens without substituting demo items for an empty catalog", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", state: "ready", name: "Пекарня", snapshot_id: "version",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData<ModuleInterfaceState>(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: "version", editable: true, supports_visual_design: true, design: { roles: {} },
    prepared_design: { roles: { customer: { visual_style: "poster" } } },
  });
  client.setQueryData(["max-module-interface-update", project.id], { state: "ready" });
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({
    plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime", resets_at: null,
  });
  const catalog = vi.mocked(getModuleCatalog);
  catalog.mockResolvedValueOnce({ items: [], next_cursor: null });
  const host = document.createElement("div");
  const root = createRoot(host);
  const screens = () => [...host.querySelectorAll("[data-interface-review]")].map(node => node.textContent);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(screens()).toEqual([expect.stringContaining("Меню пока пусто"), expect.stringContaining("Меню пока пусто")]);
    });
    expect(host.textContent).not.toContain("Капучино");
    expect(catalog).toHaveBeenCalledTimes(1);
    catalog.mockResolvedValueOnce({ items: [
      { id: "brioche", name: "Бриошь с инжиром", description: "", price_minor: 32350, in_stock: 2 },
    ], next_cursor: null });
    await act(async () => { await client.invalidateQueries({ queryKey: ["max-module-catalog", project.id] }); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(screens()).toHaveLength(2);
      for (const screen of screens()) {
        expect(screen).toContain("Бриошь с инжиром");
        expect(screen).toContain("323,5 ₽");
      }
    });
  } finally {
    await act(async () => root.unmount());
    client.clear();
    quota.mockRestore();
  }
});

it.each([
  { landing: "menu", lostResponse: false },
  { landing: "cover", lostResponse: false },
  { landing: "cover", lostResponse: true },
])("prepares the chosen cafe landing ($landing, lost response $lostResponse) once", async ({ landing, lostResponse }) => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe-poster", state: "ready", name: "Пекарня", snapshot_id: "version",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: project.snapshot_id, editable: true, supports_visual_design: true, design: { roles: {} },
    prepared_design: { roles: { customer: { home_title: "Старая обложка" } } },
  });
  client.setQueryData(["max-module-interface-update", project.id], null);
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({
    plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime", resets_at: null,
  });
  const suggest = vi.mocked(suggestModuleInterface).mockClear().mockResolvedValueOnce({
    roles: { customer: { primary: "catalog", visual_style: "poster" } },
  });
  const catalog = vi.mocked(getModuleCatalog).mockClear().mockResolvedValue({ items: [], next_cursor: null });
  const ready = {
    id: "poster", state: "ready", can_apply: true, can_cancel: true, report: { revision: 1 },
  } as Awaited<ReturnType<typeof prepareModuleInterface>>;
  const prepare = vi.mocked(prepareModuleInterface).mockClear();
  let finishStatus!: () => void;
  if (lostResponse) {
    prepare.mockRejectedValueOnce(new Error("Connection lost"));
    vi.mocked(getModuleUpdate).mockReturnValueOnce(new Promise(resolve => {
      finishStatus = () => resolve(ready);
    }));
  } else prepare.mockResolvedValueOnce(ready);
  const host = document.createElement("div");
  const root = createRoot(host);
  const button = (text: string) => [...host.querySelectorAll("button")].find(node => node.textContent === text);
  const click = async (label: string) => act(async () => button(label)!.click());
  saveModuleInterfaceBrief(project.id, "Оформи меню как плакат");
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(button("Предложить интерфейс")?.disabled).toBe(false);
    });
    await click("Предложить интерфейс");
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(button("Сразу меню")?.getAttribute("aria-pressed")).toBe("true");
      expect(catalog).toHaveBeenCalledOnce();
    });
    expect(button("Открыть меню")).toBeUndefined();
    await click("Сначала обложка");
    expect(button("Открыть меню")).toBeDefined();
    if (landing === "menu") await click("Сразу меню");
    await click("Проверить сборку");
    expect(prepare.mock.calls[0][1].design.roles.customer).toMatchObject({
      primary: landing === "menu" ? null : "catalog", visual_style: "poster",
    });
    if (lostResponse) {
      await vi.waitFor(async () => {
        await act(async () => {});
        expect(button("Сразу меню")?.disabled).toBe(true);
      });
      await click("Сразу меню");
      await act(async () => finishStatus());
    }
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(button("Применить интерфейс")).toBeDefined();
    });
    expect(host.textContent).not.toContain("Старая обложка");
    expect(host.querySelector('[role="alert"]')).toBeNull();
    expect(prepare).toHaveBeenCalledOnce();
    expect(Boolean(button("Открыть меню"))).toBe(landing === "cover");
    expect(suggest).toHaveBeenCalledOnce();
    expect(catalog).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    client.clear();
    quota.mockRestore();
    saveModuleInterfaceBrief(project.id, "");
    sessionStorage.clear();
  }
});
