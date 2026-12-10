import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import {
  actOnModuleUpdate, moduleInterfaceQuery, prepareModuleInterface, suggestModuleInterface,
  type ModuleInterfaceDesign, type ModuleProject,
} from "@/lib/api/max-module-projects";
import { saveModuleInterfaceBrief } from "@/lib/max-composer";
import { designAllowanceQuery } from "@/lib/api/design-allowance";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";

vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  getModuleUpdate: vi.fn(),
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
