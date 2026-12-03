import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import {
  getModuleCatalog, installModuleProject, moduleInterfaceQuery, moduleProjectQueryKey, moduleThemeQuery, openModulePreview,
  type ModuleInterfaceState, type ModuleProject, type ModuleThemeState,
} from "@/lib/api/max-module-projects";
import { MaxModuleProjectWorkspace } from "./MaxModuleProjectWorkspace";

const navigation = vi.hoisted(() => ({ view: "" }));

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams({ view: navigation.view }) }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("./MaxLaunchPanel", () => ({ MaxLaunchPanel: () => null }));
vi.mock("./MaxModuleInterfaceEditor", () => ({ MaxModuleInterfaceEditor: () => null }));
vi.mock("./MaxModuleSettings", () => ({ MaxModuleAppearance: () => null, MaxModuleIntegrationSettings: () => null }));
vi.mock("./MaxModuleUpdate", () => ({ MaxModuleUpdate: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  installModuleProject: vi.fn(),
  openModulePreview: vi.fn(),
  getModuleCatalog: vi.fn(),
}));

it("waits through an active install and only offers continuation when it was interrupted", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", name: "Кафе", state: "preparing", snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const key = moduleProjectQueryKey(project.id);
  client.setQueryData(key, project);
  const install = vi.mocked(installModuleProject);
  install.mockResolvedValueOnce(project);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider>));
    expect(host.querySelector("[role=status]")?.textContent).toContain("Устанавливаем модули");
    expect(host.querySelector("[aria-current=step]")?.textContent).toBe("Установка модулей");
    expect(host.querySelector("button")).toBeNull();
    expect(install).not.toHaveBeenCalled();

    await act(async () => { client.setQueryData(key, { ...project, state: "interrupted" }); });
    const resume = host.querySelector("button");
    expect(resume?.textContent).toBe("Продолжить установку");
    await act(async () => { resume?.click(); });
    await act(async () => {
      await vi.waitFor(() => expect(host.querySelector("button")).toBeNull());
    });
    expect(install).toHaveBeenCalledExactlyOnceWith(project.id);

    await act(async () => { client.setQueryData(key, { ...project, state: "ready" }); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("nav")?.textContent ?? "").toContain("Модули и интеграции");
    });
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});

it("shows all three configured roles on the installed project and opens the live cabinet only in management", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "live-cafe", name: "Кафе", state: "ready", snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleProjectQueryKey(project.id), project);
  client.setQueryData<ModuleInterfaceState>(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: "existing", editable: true,
    design: { roles: { customer: {
      home_title: "Завтрак в кафе", primary: "booking", primary_label: "Столик на двоих",
      navigation: ["cart", "booking"], screens: { catalog: { title: "Блюда", layout: "cards" } },
    } } },
    prepared_design: { roles: { customer: { home_title: "Не применено" } } },
  });
  client.setQueryData<ModuleThemeState>(moduleThemeQuery(project.id).queryKey, {
    version: 1, theme: { accent: "#345642", surface: "#eee5dc", radius: 8, font: "system" },
  });
  const request = vi.mocked(openModulePreview);
  let connect: (value: Awaited<ReturnType<typeof openModulePreview>>) => void = () => {};
  request.mockRejectedValueOnce(new Error("Preview unavailable"))
    .mockReturnValueOnce(new Promise(resolve => { connect = resolve; }));
  const catalog = vi.mocked(getModuleCatalog);
  catalog.mockResolvedValue({ items: [], next_cursor: null });
  const host = document.createElement("div");
  const root = createRoot(host);
  const render = () => root.render(<StrictMode><QueryClientProvider client={client}>
    <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
  </QueryClientProvider></StrictMode>);
  try {
    navigation.view = "app";
    await act(async () => render());
    const screens = [...host.querySelectorAll('section[aria-labelledby^="preview-role-"]')];
    expect(screens.map(screen => screen.querySelector("h3")?.textContent)).toEqual(["Клиент", "Сотрудник", "Администратор"]);
    expect(screens[0].querySelector("h4")?.textContent).toBe("Завтрак в кафе");
    expect(screens[0].textContent).toContain("Столик на двоих");
    expect(screens[0].querySelector('nav button:nth-child(2)')?.textContent).toBe("Корзина");
    expect(host.textContent).not.toContain("Не применено");
    expect(host.querySelector<HTMLElement>("[data-project-preview=true]")?.style.getPropertyValue("--preview-accent")).toBe("#345642");
    expect(host.querySelector("iframe")).toBeNull();
    expect(request).not.toHaveBeenCalled();
    const moreButton = [...screens[0].querySelectorAll<HTMLButtonElement>("nav button")].find(button => button.textContent === "Ещё");
    expect(moreButton).toBeDefined();
    await act(async () => moreButton?.click());
    const menuButton = [...screens[0].querySelectorAll("button")].find(button => button.textContent === "Меню");
    expect(menuButton).toBeDefined();
    await act(async () => menuButton?.click());
    expect(screens[0].querySelector("h4")?.textContent).toBe("Блюда");
    await vi.waitFor(() => expect(screens[0].textContent).toContain("Меню пока пусто."));
    expect(screens[0].textContent).not.toContain("Капучино");
    expect(catalog).toHaveBeenCalledWith(project.id, null, expect.any(AbortSignal));
    catalog.mockResolvedValue({ items: [
      { id: "latte", name: "Латте с фисташкой", description: "250 мл", price_minor: 27750, in_stock: 1 },
      { id: "cake", name: "Медовик", description: "", price_minor: 29000, in_stock: 0 },
    ], next_cursor: null });
    await act(async () => { await client.invalidateQueries({ queryKey: ["max-module-catalog", project.id] }); });
    await vi.waitFor(() => expect(screens[0].querySelector("ul[data-layout=cards]")?.textContent)
      .toContain("277,5 ₽"));
    expect(screens[0].textContent).toContain("Латте с фисташкой");
    expect(screens[0].textContent).toContain("МедовикНет в наличии");
    expect(screens[0].querySelector('[aria-label="Добавить «Медовик»"]')).toBeNull();
    const item = [...screens[0].querySelectorAll("button")].find(button => button.textContent === "Медовик");
    expect(item).toBeDefined();
    await act(async () => item?.click());
    expect(screens[0].querySelector("h4")?.textContent).toBe("Медовик");
    expect(screens[0].textContent).toContain("290 ₽");
    const addSoldOut = [...screens[0].querySelectorAll("button")].find(button => button.textContent === "Добавить в корзину");
    expect(addSoldOut?.disabled).toBe(true);
    const back = [...screens[0].querySelectorAll("button")].find(button => button.textContent === "Назад в меню");
    await act(async () => back?.click());
    expect(screens[0].querySelector("h4")?.textContent).toBe("Блюда");
    const add = screens[0].querySelector<HTMLButtonElement>('[aria-label="Добавить «Латте с фисташкой»"]')!;
    await act(async () => add.click());
    expect(add.disabled).toBe(true);
    const scenes = host.querySelector('[aria-label="Состояние макета"]');
    const errorScene = [...(scenes?.querySelectorAll("button") ?? [])].find(button => button.textContent === "Ошибка");
    await act(async () => errorScene?.click());
    expect(screens.every(screen => screen.textContent?.includes("Не удалось загрузить"))).toBe(true);
    const appScene = [...(scenes?.querySelectorAll("button") ?? [])].find(button => button.textContent === "Приложение");
    await act(async () => appScene?.click());
    expect(screens[0].querySelector("h4")?.textContent).toBe("Блюда");

    navigation.view = "operations";
    await act(async () => render());
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("button")?.textContent).toBe("Повторить подключение");
    });
    expect(request).toHaveBeenCalledExactlyOnceWith(project.id);
    await act(async () => { host.querySelector("button")?.click(); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.textContent).toContain("Подключаем кабинет");
      expect(host.querySelector("button")).toBeNull();
    });
    await act(async () => connect({ url: "https://example.test/cabinet", expires_at: "2027-01-01T10:00:00Z" }));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("iframe")?.getAttribute("src")).toBe("https://example.test/cabinet");
    });
    expect(host.querySelector("iframe")?.title).toBe("Кабинет администратора");
    expect(request).toHaveBeenCalledTimes(2);

    catalog.mockClear();
    catalog.mockResolvedValue({ items: [], next_cursor: null });
    navigation.view = "app";
    await act(async () => render());
    await vi.waitFor(() => expect(catalog).toHaveBeenCalledWith(project.id, null, expect.any(AbortSignal)));
  } finally {
    await act(async () => root.unmount());
    client.clear();
    navigation.view = "";
    request.mockReset();
    catalog.mockReset();
  }
});
