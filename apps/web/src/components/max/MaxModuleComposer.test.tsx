import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { createModuleProject, installModuleProject, type ModuleProject } from "@/lib/api/max-module-projects";
import { readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { testAppearanceCatalog } from "@/lib/__tests__/fixtures/module-appearance-catalog";
import { MaxModuleComposer } from "./MaxModuleComposer";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  createModuleProject: vi.fn(),
  installModuleProject: vi.fn(),
}));

function changeText(input: HTMLInputElement | HTMLTextAreaElement, value: string) {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value")?.set?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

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
  const button = (name: string) => [...host.querySelectorAll("button")].find(node =>
    (node.getAttribute("aria-label") ?? node.textContent?.trim()) === name);
  const brief = withBrief ? "Покажи блюда плиткой и вынеси корзину вниз." : "";
  const intentKey = "yleum:module-composer:v1:composer-flow-fixture:create";
  const priorRequest = "12345678-9abc-4def-8012-3456789abcde";
  window.sessionStorage.setItem(intentKey, JSON.stringify({
    signature: JSON.stringify([project.name, project.composition]),
    id: priorRequest,
  }));
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey="composer-flow-fixture" />
    </QueryClientProvider>));
    const name = host.querySelector<HTMLInputElement>("#module-project-name")!;
    await act(async () => {
      changeText(name, project.name);
      if (withBrief) {
        const prompt = [...host.querySelectorAll("textarea")].find(item =>
          item.parentElement?.textContent?.includes("Каким должен быть интерфейс?"))!;
        changeText(prompt, brief);
      }
    });
    expect(host.querySelector("h1")?.textContent).toBe("Начнём с основ");
    expect(host.querySelectorAll('[aria-labelledby^="preview-role-"]')).toHaveLength(1);
    expect(host.querySelector("[data-role=customer] header")?.textContent).toBe(project.name);
    await act(async () => host.querySelector("form")?.requestSubmit());
    expect(createModuleProject).not.toHaveBeenCalled();
    await act(async () => button("К модулям")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Выберите модули");
    await act(async () => button("Основное")?.click());
    expect(host.querySelector<HTMLInputElement>("#module-project-name")?.value).toBe(project.name);
    await act(async () => button("Предпросмотр")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Ваше приложение в действии");
    expect(createModuleProject).not.toHaveBeenCalled();
    if (withBrief) expect(host.textContent).toContain(brief);
    const build = button(withBrief ? "Собрать и открыть ИИ-редактор" : "Собрать приложение");
    expect(build?.disabled).toBe(false);
    await act(async () => build?.click());
    expect(createModuleProject).toHaveBeenCalledExactlyOnceWith({
      name: project.name, composition: project.composition, request_id: priorRequest,
    });
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
    const anchor = withBrief ? "#module-interface-title" : "";
    expect(push).toHaveBeenCalledExactlyOnceWith(`/max/modules/cafe-preview?view=app${anchor}`);
    expect(readModuleInterfaceBrief(project.id)).toBe(brief);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    window.sessionStorage.removeItem(intentKey);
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
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Модули"]')?.click());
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

it("retries the catalog, restores appearance per owner, and reuses a create receipt only for the same choices", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  const ownerKey = "composer-appearance-fixture";
  const intentKey = `yleum:module-composer:v1:${ownerKey}:create`;
  const project: ModuleProject = {
    id: "appearance-preview", name: "Мука и кофе", state: "pending",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking", "payments", "analytics"], integrations: [] },
  };
  const create = vi.mocked(createModuleProject);
  const catalog = vi.fn()
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockImplementation(async () => Response.json(testAppearanceCatalog));
  vi.stubGlobal("fetch", catalog);
  const localDrafts = new Map<string, string>();
  vi.stubGlobal("localStorage", {
    getItem: (key: string) => localDrafts.get(key) ?? null,
    setItem: (key: string, value: string) => localDrafts.set(key, value),
  });
  create.mockRejectedValueOnce(new Error("create interrupted"))
    .mockRejectedValueOnce(new Error("create interrupted")).mockResolvedValue(project);
  vi.mocked(installModuleProject).mockResolvedValue({ ...project, state: "ready" });
  const host = document.createElement("div");
  document.body.append(host);
  const client = new QueryClient();
  const root = createRoot(host);
  const render = async (owner: string, browser: number) => await act(async () => root.render(<QueryClientProvider client={client}>
    <MaxModuleComposer key={browser} email="owner@example.test" ownerKey={owner} />
  </QueryClientProvider>));
  const button = (name: string, parent: ParentNode = host) => [...parent.querySelectorAll("button")].find(node =>
    (node.getAttribute("aria-label") ?? node.textContent?.trim()) === name);
  const click = async (name: string, parent?: ParentNode) => {
    const item = button(name, parent);
    expect(item).toBeDefined();
    await act(async () => item?.click());
  };
  const radio = (id: string) => host.querySelector<HTMLInputElement>(`input[type=radio][value="${id}"]`);
  const choose = async (id: string) => {
    expect(radio(id)).not.toBeNull();
    await act(async () => radio(id)?.click());
  };
  const enterName = () => act(async () => changeText(host.querySelector<HTMLInputElement>("#module-project-name")!, project.name));

  try {
    await render(ownerKey, 1);
    await enterName();
    await click("К модулям");
    await click("К оформлению");
    expect(document.activeElement?.textContent).toBe("Настройте стиль");
    await act(async () => vi.waitFor(() => expect(catalog).toHaveBeenCalledTimes(1)));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("[role=alert]")?.textContent).toContain("Не удалось загрузить цвета и шрифты");
    });
    await click("Повторить загрузку");
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(radio("graphite")).not.toBeNull();
    });
    expect(catalog).toHaveBeenLastCalledWith("/api/max/module-projects/appearance/catalog", expect.objectContaining({ credentials: "include" }));
    expect(document.head.querySelector(`link[href$="${testAppearanceCatalog.font_stylesheet}"]`)).not.toBeNull();

    expect(radio("mocha")).toBeNull();
    await click("Показать все (7)");
    await choose("mocha");
    await click("Живое превью");
    expect(button("Живое превью")?.getAttribute("aria-pressed")).toBe("true");
    await click("Настройки");
    expect(radio("mocha")?.checked).toBe(true);
    await click("Свернуть список");
    await click("Живое превью");
    await click("Модули");
    await click("К оформлению");
    expect(button("Настройки")?.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement?.textContent).toBe("Настройте стиль");
    expect(radio("mocha")?.checked).toBe(true);
    await click("Тройки");
    await choose("espresso");
    await choose("manrope");
    await click("Пары", host.querySelector('[aria-label="Типографика"]')!);
    await choose("lora-onest");
    const preview = () => host.querySelector<HTMLElement>("[data-preview-layout=draft]");
    expect(preview()?.dataset.previewPalette).toBe("espresso");
    expect(preview()?.style.getPropertyValue("--preview-banner")).toBe(testAppearanceCatalog.palettes.find(({ id }) => id === "espresso")?.tokens.banner);
    expect(preview()?.style.getPropertyValue("--preview-heading-font")).toContain("Yleum Module Lora");
    await click("К предпросмотру");
    expect(preview()?.dataset.previewTypography).toBe("lora-onest");
    await click("Собрать приложение");
    const failed = create.mock.calls[0][0];
    expect(failed.appearance).toEqual({ palette_id: "espresso", typography_id: "lora-onest" });

    await render("another-owner", 2);
    expect(preview()?.dataset.previewPalette).toBeUndefined();
    await render(ownerKey, 3);
    expect(preview()?.dataset.previewPalette).toBe("espresso");
    await enterName();
    await click("Оформление");
    expect(radio("espresso")?.checked).toBe(true);
    expect(radio("lora-onest")?.checked).toBe(true);
    await click("К предпросмотру");
    await click("Собрать приложение");
    expect(create.mock.calls[1][0]).toEqual(failed);
    await click("Оформление");
    await click("Сбросить цвета");
    await click("К предпросмотру");
    await click("Собрать приложение");
    expect(create.mock.calls[2][0].appearance).toEqual({ typography_id: "lora-onest" });
    expect(create.mock.calls[2][0].request_id).not.toBe(failed.request_id);
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    document.head.querySelector(`link[href$="${testAppearanceCatalog.font_stylesheet}"]`)?.remove();
    client.clear();
    window.sessionStorage.removeItem(intentKey);
    vi.unstubAllGlobals();
  }
});
