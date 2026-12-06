import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { createModuleProject, installModuleProject, type ModuleProject } from "@/lib/api/max-module-projects";
import { readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { MaxModuleComposer } from "./MaxModuleComposer";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  createModuleProject: vi.fn(),
  installModuleProject: vi.fn(),
}));

it.each([false, true])("opens the installation workspace with interface brief=%s", async withBrief => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  const project: ModuleProject = {
    id: "cafe-preview", name: "Кофе рядом", state: "pending",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking", "payments", "analytics"], integrations: [] },
  };
  vi.mocked(createModuleProject).mockResolvedValue(project);
  vi.mocked(installModuleProject).mockResolvedValue({ ...project, state: "preparing" });
  const client = new QueryClient();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const button = (name: string) => [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === name);
  const brief = withBrief ? "Покажи блюда плиткой и вынеси корзину вниз." : "";
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey="composer-flow-fixture" />
    </QueryClientProvider>));
    const name = host.querySelector<HTMLInputElement>("#module-project-name")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(name, project.name);
      name.dispatchEvent(new Event("input", { bubbles: true }));
      if (withBrief) {
        const prompt = [...host.querySelectorAll("textarea")].find(item =>
          item.parentElement?.textContent?.includes("Каким должен быть интерфейс?"))!;
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")?.set?.call(prompt, brief);
        prompt.dispatchEvent(new Event("input", { bubbles: true }));
      }
    });
    expect(host.querySelector("#composer-brief-title")?.textContent).toBe("ИИ-фронтенд");
    expect(host.querySelectorAll('[aria-labelledby^="preview-role-"]')).toHaveLength(1);
    expect(host.querySelector("[data-role=customer] header")?.textContent).toBe(project.name);
    await act(async () => button("К предпросмотру")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Ваше приложение в действии");
    expect(createModuleProject).not.toHaveBeenCalled();
    if (withBrief) expect(host.textContent).toContain(brief);
    const build = button(withBrief ? "Собрать и открыть ИИ-редактор" : "Собрать приложение");
    expect(build?.disabled).toBe(false);
    await act(async () => build?.click());
    expect(createModuleProject).toHaveBeenCalledExactlyOnceWith({
      name: project.name, composition: project.composition, request_id: expect.any(String),
    });
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
    const anchor = withBrief ? "#module-interface-title" : "";
    expect(push).toHaveBeenCalledExactlyOnceWith(`/max/modules/cafe-preview?view=app${anchor}`);
    expect(readModuleInterfaceBrief(project.id)).toBe(brief);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    saveModuleInterfaceBrief(project.id, "");
  }
});

it("offers add-ons separately and selects only the required form with the calculator", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const client = new QueryClient();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey="composer-addons-fixture" />
    </QueryClientProvider>));
    const addons = host.querySelector('[aria-labelledby="composer-addons-title"]')!;
    const checkbox = (name: string) => addons.querySelector<HTMLInputElement>(`[aria-label="${name}"]`)!;
    expect(addons.querySelectorAll('input[type="checkbox"]:checked')).toHaveLength(0);
    await act(async () => checkbox("Расчёт цены").click());
    expect(checkbox("Анкеты").checked).toBe(true);
    expect(checkbox("Анкеты").disabled).toBe(true);
    expect(checkbox("Заявки").checked).toBe(false);
    expect(checkbox("PDF").checked).toBe(false);
    await act(async () => checkbox("Расчёт цены").click());
    expect(checkbox("Анкеты").checked).toBe(false);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
  }
});
