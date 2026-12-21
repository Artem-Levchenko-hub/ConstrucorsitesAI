import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { webcrypto } from "node:crypto";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createModuleProject, installModuleProject, type ModuleProject } from "@/lib/api/max-module-projects";
import { modules, readModuleInterfaceBrief, saveModuleInterfaceBrief } from "@/lib/max-composer";
import { emptyModuleDraft, moduleDraftKey, moduleDraftRequestId, parseModuleDraft, readModuleDraftRows, readModuleStorage, saveModuleDraft } from "@/lib/max-module-draft";
import { testAppearanceCatalog } from "@/lib/__tests__/fixtures/module-appearance-catalog";
import { MaxModuleComposer } from "./MaxModuleComposer";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: push }) }));
vi.mock("@/lib/api/account", () => ({
  getBillingUsage: async () => ({ entitlements: [{ key: "max_projects", limit: 1, used: 1, exceeded: false }] }),
}));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  createModuleProject: vi.fn(),
  installModuleProject: vi.fn(),
}));

beforeEach(() => { vi.stubGlobal("crypto", webcrypto); });
afterEach(() => { vi.unstubAllGlobals(); });

function changeText(input: HTMLInputElement | HTMLTextAreaElement, value: string) {
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input), "value")?.set?.call(input, value);
  input.dispatchEvent(new Event("input", { bubbles: true }));
}

it.each([
  { withBrief: false, home: {} },
  { withBrief: false, home: { home_description: "А".repeat(500) } },
  { withBrief: true, home: { home_title: "Тёплый берег" } },
  { withBrief: true, home: { home_title: "Кофе у реки", home_description: "Печём булочки с корицей, варим кофе у воды." } },
])("keeps the customer introduction when opening the workspace (case %#)", async ({ withBrief, home }) => {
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
  const draftId = "a1234567-0000-4000-8000-123456789012";
  const key = moduleDraftKey("composer-flow-fixture", draftId);
  client.setQueryData(["composer-project-slots", "composer-flow-fixture"], { used: 1, limit: 1, exceeded: false });
  saveModuleDraft(key, emptyModuleDraft);
  const originalRequestId = await moduleDraftRequestId(draftId, JSON.stringify([project.name, project.composition]));
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey="composer-flow-fixture" initialDraftId={draftId} />
    </QueryClientProvider>));
    expect(host.querySelector('a[href="/billing/plan"]')?.parentElement?.textContent).toContain("1 из 1");
    const name = host.querySelector<HTMLInputElement>("#module-project-name")!;
    await act(async () => {
      changeText(name, project.name);
      const field = (text: string) => [...host.querySelectorAll("label")].find(label =>
        label.querySelector("span")?.textContent === text)!.querySelector<HTMLInputElement | HTMLTextAreaElement>("input, textarea")!;
      changeText(field("Заголовок на главном экране"), ` ${home.home_title ?? ""} `);
      changeText(field("О компании"), home.home_description ?? "  ");
      if (withBrief) {
        changeText(field("Каким должен быть интерфейс?"), brief);
      }
    });
    expect(host.querySelector("h1")?.textContent).toBe("Начнём с основ");
    expect(host.querySelector('[aria-labelledby="preset-title"]')).not.toBeNull();
    expect(host.querySelectorAll('[aria-labelledby^="preview-role-"]')).toHaveLength(1);
    expect(host.querySelector("[data-role=customer] header")?.textContent).toBe(project.name);
    await act(async () => host.querySelector("form")?.requestSubmit());
    expect(createModuleProject).not.toHaveBeenCalled();
    await act(async () => button("К модулям")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Выберите модули");
    expect(host.querySelector('[aria-labelledby="preset-title"]')).toBeNull();
    const saved = parseModuleDraft(readModuleStorage(key))!;
    window.localStorage.setItem(key, JSON.stringify({ ...saved, name: "Название из другой вкладки" }));
    const booking = host.querySelector<HTMLInputElement>('input[aria-label="Бронирование"]')!;
    await act(async () => booking.click());
    await act(async () => booking.click());
    expect(parseModuleDraft(readModuleStorage(key))?.name).toBe("Название из другой вкладки");
    await act(async () => button("Основное")?.click());
    const restoredName = host.querySelector<HTMLInputElement>("#module-project-name")!;
    expect(restoredName.value).toBe("Название из другой вкладки");
    await act(async () => changeText(restoredName, project.name));
    await act(async () => button("Предпросмотр")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Ваше приложение в действии");
    expect(createModuleProject).not.toHaveBeenCalled();
    if (withBrief) expect(host.textContent).toContain(brief);
    const customer = host.querySelector("[data-role=customer]");
    if (home.home_title) expect(customer?.querySelector("h4")?.textContent).toBe(home.home_title);
    if (home.home_description) expect(customer?.textContent).toContain(home.home_description);
    expect(document.querySelector('aside[aria-label="Выбор аналитики"]')).toBeNull();
    const build = button(withBrief ? "Собрать и открыть ИИ-редактор" : "Собрать приложение");
    expect(build?.disabled).toBe(false);
    await act(async () => build?.click());
    await act(async () => vi.waitFor(() => expect(push).toHaveBeenCalledOnce()));
    expect(createModuleProject).toHaveBeenCalledExactlyOnceWith({
      name: project.name, composition: project.composition, request_id: originalRequestId, ...home,
    });
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
    const anchor = withBrief ? "&section=interface#module-interface-title" : "";
    expect(push).toHaveBeenCalledExactlyOnceWith(`/max/modules/cafe-preview?view=app${anchor}`);
    expect(readModuleInterfaceBrief(project.id)).toBe(brief);
    expect(parseModuleDraft(readModuleStorage(key))).toBeNull();
    saveModuleDraft(key, { ...emptyModuleDraft, name: "Устаревшая вкладка" });
    expect(parseModuleDraft(readModuleStorage(key))).toBeNull();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    window.localStorage.removeItem(key);
    saveModuleInterfaceBrief(project.id, "");
  }
});

it("previews modules without changing the creation draft and adds the calculator explicitly", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  const client = new QueryClient();
  const host = document.createElement("div");
  document.body.append(host);
  const submit = vi.fn();
  host.addEventListener("submit", submit);
  const root = createRoot(host);
  const owner = "composer-addons-fixture";
  const originalUrl = window.location.href;
  const originalState = window.history.state;
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]');
  const previewLabel = (name: string) => `Как работает модуль «${name}»`;
  const previewLabels = (scope: ParentNode) => [...scope.querySelectorAll('button[aria-label^="Как работает модуль «"]')]
    .map(button => button.getAttribute("aria-label")).sort();
  const click = async (scope: ParentNode, name: string) => {
    const button = [...scope.querySelectorAll("button")].find(item =>
      item.getAttribute("aria-label") === name || item.textContent?.trim() === name);
    expect(button?.disabled).toBe(false);
    await act(async () => button!.click());
  };
  const prices = () => [...(dialog()?.textContent ?? "").matchAll(/(\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?)\s*₽/g)]
    .map(([, value]) => Number(value.replace(/\s/g, "").replace(",", ".")));
  window.history.replaceState(null, "", "/max/modules?preset=retail");
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey={owner} presetId="retail" />
    </QueryClientProvider>));
    expect(readModuleDraftRows(owner)).toBe("[]");
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Модули"]')?.click());
    const savedId = new URLSearchParams(window.location.search).get("draft");
    expect(savedId).toBeTruthy();
    const key = moduleDraftKey(owner, savedId!);
    expect(parseModuleDraft(readModuleStorage(key))?.selection?.preset).toBe("retail");
    expect(previewLabels(host)).toEqual(modules.filter(module => !module.addon).map(module => previewLabel(module.name)).sort());
    expect(host.querySelector('[aria-labelledby="composer-addons-title"]')).toBeNull();
    expect(host.querySelector('[aria-labelledby="composer-integrations-title"]')).toBeNull();
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Дополнения"]')?.click());
    const addons = host.querySelector('[aria-labelledby="composer-addons-title"]')!;
    const checkbox = (name: string) => addons.querySelector<HTMLInputElement>(`[aria-label="${name}"]`)!;
    expect(previewLabels(addons)).toEqual(modules.filter(module => module.addon).map(module => previewLabel(module.name)).sort());
    expect(addons.querySelectorAll('input[type="checkbox"]:checked')).toHaveLength(0);
    const before = readModuleStorage(key);
    await click(addons, previewLabel("Расчёт цены"));
    const titleId = dialog()?.getAttribute("aria-labelledby");
    expect(document.getElementById(titleId ?? "")?.textContent).toContain("Расчёт цены");
    const initialPrices = prices();
    expect(initialPrices.length).toBeGreaterThan(0);
    await click(dialog()!, "+1 м²");
    expect(prices().some((price, index) => price > (initialPrices[index] ?? Infinity))).toBe(true);
    expect(checkbox("Расчёт цены").checked).toBe(false);
    expect(readModuleStorage(key)).toBe(before);
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
    expect(dialog()).toBeNull();
    expect(readModuleStorage(key)).toBe(before);

    await click(addons, previewLabel("Расчёт цены"));
    await click(dialog()!, "Добавить модуль");
    expect(dialog()).toBeNull();
    expect(checkbox("Расчёт цены").checked).toBe(true);
    expect(checkbox("Анкеты").checked).toBe(true);
    expect(checkbox("Анкеты").disabled).toBe(true);
    expect(checkbox("Заявки").checked).toBe(false);
    expect(checkbox("PDF").checked).toBe(false);
    expect(submit).not.toHaveBeenCalled();
    expect(createModuleProject).not.toHaveBeenCalled();
    expect(installModuleProject).not.toHaveBeenCalled();
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Модули"]')?.click());
    await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Дополнения"]')?.click());
    const restored = host.querySelector('[aria-labelledby="composer-addons-title"]')!;
    expect(restored.querySelector<HTMLInputElement>('[aria-label="Расчёт цены"]')?.checked).toBe(true);
    await act(async () => restored.querySelector<HTMLInputElement>('[aria-label="Расчёт цены"]')?.click());
    expect(restored.querySelector<HTMLInputElement>('[aria-label="Анкеты"]')?.checked).toBe(false);

    const payment = host.querySelector<HTMLInputElement>('input[aria-label="ЮKassa"]')!;
    const card = payment.closest("label")!;
    const selectionArea = payment.closest("[oai-annotation-container]");
    expect(selectionArea?.closest("section")?.getAttribute("aria-labelledby")).toBe("composer-integrations-title");
    expect(payment.closest("[oai-annotatable]")).toBe(card);
    expect(card.getAttribute("oai-annotatable")).toBe("ЮKassa");

    await act(async () => card.click());
    expect(payment.checked).toBe(true);
    expect(parseModuleDraft(readModuleStorage(key))?.selection?.integrations).toEqual(["yookassa"]);
  } finally {
    await act(async () => root.unmount());
    const id = new URLSearchParams(window.location.search).get("draft");
    if (id) window.localStorage.removeItem(moduleDraftKey(owner, id));
    window.history.replaceState(originalState, "", originalUrl);
    host.remove();
    client.clear();
  }
});

it("retries the catalog, restores appearance per owner, and reuses a create receipt only for the same choices", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  const ownerKey = "composer-appearance-fixture";
  const draftId = "b1234567-0000-4000-8000-123456789012";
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
  const render = async (owner: string, browser: number) => {
    const key = moduleDraftKey(owner, draftId);
    if (!localDrafts.has(key)) saveModuleDraft(key, emptyModuleDraft);
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer key={browser} email="owner@example.test" ownerKey={owner} initialDraftId={draftId} />
    </QueryClientProvider>));
  };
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
    await click("К дополнениям");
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

    expect(button("Предыдущая страница — Цветовые палитры")?.getAttribute("aria-disabled")).toBe("true");
    await click("Следующая страница — Цветовые палитры");
    expect(button("Следующая страница — Цветовые палитры")?.getAttribute("aria-disabled")).toBe("true");
    await choose("mocha");
    await click("Живое превью");
    expect(button("Живое превью")?.getAttribute("aria-pressed")).toBe("true");
    await click("Настройки");
    expect(radio("mocha")?.checked).toBe(true);
    await click("Живое превью");
    await click("Модули");
    await click("К дополнениям");
    await click("К оформлению");
    expect(button("Настройки")?.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement?.textContent).toBe("Настройте стиль");
    expect(radio("mocha")?.checked).toBe(true);
    await click("Своя");
    expect(host.querySelectorAll('input[type="color"]')).toHaveLength(2);
    expect(host.querySelector<HTMLElement>('[data-preview-layout="draft"]')?.style.getPropertyValue("--preview-accent")).toBe("#4A2D2A");
    await click("Тройки");
    await choose("espresso");
    await choose("manrope");
    await click("Пары", host.querySelector('[aria-label="Типографика"]')!);
    await choose("lora-onest");
    const preview = () => host.querySelector<HTMLElement>("[data-preview-layout=draft]");
    expect(preview()?.dataset.previewPalette).toBe("espresso");
    expect(preview()?.style.getPropertyValue("--preview-banner")).toBe(testAppearanceCatalog.palettes.find(({ id }) => id === "espresso")?.tokens.banner);
    expect(preview()?.style.getPropertyValue("--preview-heading-font")).toContain("Yleum Module Lora");
    const advance = button("К предпросмотру")!;
    await click("К предпросмотру");
    // The browser runs the original button's default action after the click handler.
    expect(advance.type).toBe("button");
    expect(create).not.toHaveBeenCalled();
    expect(preview()?.dataset.previewTypography).toBe("lora-onest");
    await click("Собрать приложение");
    await act(async () => vi.waitFor(() => expect(create).toHaveBeenCalledTimes(1)));
    const failed = create.mock.calls[0][0];
    expect(failed.appearance).toEqual({ palette_id: "espresso", typography_id: "lora-onest" });

    await render("another-owner", 2);
    expect(preview()?.dataset.previewPalette).toBeUndefined();
    await render(ownerKey, 3);
    expect(preview()?.dataset.previewPalette).toBe("espresso");
    expect(host.querySelector("h1")?.textContent).toBe("Ваше приложение в действии");
    await click("Основное");
    expect(host.querySelector<HTMLInputElement>("#module-project-name")?.value).toBe(project.name);
    await click("Оформление");
    expect(radio("espresso")?.checked).toBe(true);
    expect(radio("lora-onest")?.checked).toBe(true);
    await click("К предпросмотру");
    await click("Собрать приложение");
    await act(async () => vi.waitFor(() => expect(create).toHaveBeenCalledTimes(2)));
    expect(create.mock.calls[1][0]).toEqual(failed);
    await click("Оформление");
    await click("Сбросить цвета");
    await click("К предпросмотру");
    await click("Собрать приложение");
    await act(async () => vi.waitFor(() => expect(installModuleProject).toHaveBeenCalledOnce()));
    expect(create.mock.calls[2][0].appearance).toEqual({ typography_id: "lora-onest" });
    expect(create.mock.calls[2][0].request_id).not.toBe(failed.request_id);
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
  } finally {
    await act(async () => root.unmount());
    host.remove();
    document.head.querySelector(`link[href$="${testAppearanceCatalog.font_stylesheet}"]`)?.remove();
    client.clear();
    vi.unstubAllGlobals();
  }
});
