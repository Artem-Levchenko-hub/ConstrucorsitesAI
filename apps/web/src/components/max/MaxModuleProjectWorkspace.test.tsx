import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/client";
import {
  getLiveManagement, getModuleCatalog, getModuleProject, installModuleProject, moduleAppearanceCatalogQuery, moduleInterfaceQuery, moduleProjectQueryKey,
  moduleThemeQuery, openModulePreview, saveModuleTheme,
  type ModuleInterfaceState, type ModuleProject, type ModuleThemeState,
} from "@/lib/api/max-module-projects";
import { testAppearanceCatalog } from "@/lib/__tests__/fixtures/module-appearance-catalog";
import { MaxModuleProjectWorkspace } from "./MaxModuleProjectWorkspace";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";

const navigation = vi.hoisted(() => ({ view: "", section: "" }));

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams(navigation) }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("./MaxProjectConnections", () => ({ MaxProjectConnections: () => null }));
vi.mock("./MaxProjectSetupDialog", () => ({ MaxProjectSetupDialog: () => null }));
vi.mock("./MaxLaunchPanel", () => ({ MaxLaunchPanel: () => null }));
vi.mock("./MaxModuleInterfaceEditor", () => ({ MaxModuleInterfaceEditor: () => <section data-design-chat=""><input aria-label="Черновик диалога" /></section> }));
vi.mock("./MaxModuleUpdate", async original => ({ ...await original<typeof import("./MaxModuleUpdate")>(), MaxModuleUpdate: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  getModuleProject: vi.fn(),
  installModuleProject: vi.fn(),
  getLiveManagement: vi.fn(),
  openModulePreview: vi.fn(),
  getModuleCatalog: vi.fn(),
  saveModuleTheme: vi.fn(),
}));

it("keeps the tabs, each working pane, its focus and draft mounted when switching app views", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "app-tabs", name: "Пекарня", state: "ready", snapshot_id: "tab-fixture",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleProjectQueryKey(project.id), project);
  client.setQueryData(moduleInterfaceQuery(project).queryKey, { snapshot_id: project.snapshot_id, editable: true, design: { roles: {} } });
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  vi.mocked(getModuleCatalog).mockResolvedValue({ items: [], next_cursor: null });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = async (section: string) => {
    navigation.view = "app";
    navigation.section = section;
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider>));
  };
  try {
    await render("preview");
    const stage = host.querySelector('[data-step="app"]');
    const projectNav = host.querySelector('nav[aria-label="Этапы настройки приложения"]');
    const previewPane = host.querySelector<HTMLDivElement>('[data-app-pane="preview"]')!;
    const preview = previewPane.querySelector('[data-preview-layout="project"]');
    const talk = host.querySelector<HTMLAnchorElement>('[data-app-tab="interface"]')!;
    expect(preview).toBeTruthy();
    expect(host.querySelector("[data-design-chat]")).toBeNull();
    previewPane.scrollTop = 30;
    talk.focus();

    await render("interface");
    expect(host.querySelector('[data-step="app"]')).toBe(stage);
    expect(host.querySelector('nav[aria-label="Этапы настройки приложения"]')).toBe(projectNav);
    expect(projectNav?.querySelector('[data-app-tab="preview"]')?.getAttribute("href")).toBe("/max/modules/app-tabs?view=app");
    expect(document.activeElement).toBe(talk);
    expect(previewPane.hidden).toBe(true);
    const chatPane = host.querySelector<HTMLDivElement>('[data-app-pane="interface"]')!;
    const draft = chatPane.querySelector("input")!;
    expect(chatPane.hidden).toBe(false);
    draft.value = "Сделай плакат";
    chatPane.scrollTop = 18;

    await render("preview");
    expect(chatPane.hidden).toBe(true);
    expect(previewPane.hidden).toBe(false);
    expect(previewPane.querySelector('[data-preview-layout="project"]')).toBe(preview);
    expect(previewPane.scrollTop).toBe(30);
    await render("interface");
    expect(chatPane.querySelector("input")).toBe(draft);
    expect(draft.value).toBe("Сделай плакат");
    expect(chatPane.scrollTop).toBe(18);
  } finally {
    await act(async () => root.unmount());
    client.clear();
    host.remove();
    navigation.view = "";
    navigation.section = "";
  }
});

it("lets a retained design draft switch tabs while still guarding an exit from the project step", async () => {
  const oldUrl = location.href;
  history.replaceState(history.state, "", "/max/modules/app-tabs?view=app&section=interface");
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  function Links() {
    useMaxWorkspaceDraftGuard(true, false, "app");
    return <div data-module-flow onClick={event => event.preventDefault()}>
      <a data-app-tab="preview" href="?view=app&section=preview">Три экрана</a>
      <a data-app-tab="preview" href="?view=app">Приложение</a>
      <a href="?view=modules">Модули</a>
    </div>;
  }
  try {
    await act(async () => root.render(<Links />));
    for (const tab of host.querySelectorAll<HTMLAnchorElement>("[data-app-tab]")) tab.click();
    expect(confirm).not.toHaveBeenCalled();
    host.querySelector<HTMLAnchorElement>('a[href="?view=modules"]')?.click();
    expect(confirm).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    confirm.mockRestore();
    history.replaceState(history.state, "", oldUrl);
  }
});

async function waitForWorkspace(check: () => void) {
  await vi.waitFor(async () => {
    await act(async () => {});
    check();
  });
}

it("automatically resumes an interrupted installation once and waits for confirmed readiness", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", name: "Кафе", state: "preparing", snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const interrupted: ModuleProject = { ...project, state: "interrupted" };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const key = moduleProjectQueryKey(project.id);
  client.setQueryData(key, project);
  const status = vi.mocked(getModuleProject).mockReset().mockResolvedValue(project);
  const install = vi.mocked(installModuleProject).mockReset().mockResolvedValueOnce(interrupted).mockResolvedValueOnce(project);
  const host = document.createElement("div");
  const root = createRoot(host);
  const render = () => act(async () => root.render(<StrictMode><QueryClientProvider client={client}>
    <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
  </QueryClientProvider></StrictMode>));
  const refresh = (record: ModuleProject) => act(async () => {
    status.mockResolvedValue(record);
    await client.refetchQueries({ queryKey: key });
  });
  const readyNavigation = 'nav[aria-label="Этапы настройки приложения"]';
  try {
    navigation.view = "modules";
    await render();
    expect(host.querySelector("[role=status]")?.textContent).toContain("Устанавливаем модули");
    expect(host.querySelector("[aria-current=step]")?.textContent).toBe("Установка модулей");
    expect(host.querySelector("button")).toBeNull();
    expect(install).not.toHaveBeenCalled();

    await refresh(interrupted);
    await waitForWorkspace(() => {
      expect(install).toHaveBeenCalledExactlyOnceWith(project.id);
      expect(host.querySelector("button")?.textContent).toBe("Продолжить установку");
    });

    await act(async () => root.render(null));
    await render();
    await waitForWorkspace(() => expect(client.isFetching({ queryKey: key })).toBe(0));
    expect(install).toHaveBeenCalledExactlyOnceWith(project.id);

    await act(async () => { host.querySelector("button")?.click(); });
    await waitForWorkspace(() => expect(host.querySelector("button")).toBeNull());
    expect(install.mock.calls).toEqual([[project.id], [project.id]]);
    expect(host.querySelector(readyNavigation)).toBeNull();

    await refresh({ ...project, state: "ready" });
    await waitForWorkspace(() => {
      expect(host.querySelectorAll(`${readyNavigation} a`)).toHaveLength(7);
      expect(document.querySelector('aside[aria-label="Выбор аналитики"]')).toBeNull();
      expect(host.querySelector("footer a:last-child")?.getAttribute("href")).toBe("/max/modules/cafe?view=operations");
    });
    expect(install).toHaveBeenCalledTimes(2);
  } finally {
    await act(async () => root.unmount());
    client.clear();
    sessionStorage.removeItem(`yleum:max:module-install-resumed:${project.id}`);
  }
});

it("continues after a long capacity gap without clicking or restarting a finished project", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "queued-shop", name: "Красота", state: "capacity", snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient();
  const key = moduleProjectQueryKey(project.id);
  const status = vi.mocked(getModuleProject).mockReset().mockResolvedValue(project);
  const install = vi.mocked(installModuleProject).mockReset()
    .mockRejectedValueOnce(new ApiError(0, { code: "internal_error", message: "Network error" }))
    .mockResolvedValueOnce({ ...project, state: "ready" });
  const host = document.createElement("div");
  const root = createRoot(host);
  const now = Date.now();
  const clock = vi.spyOn(Date, "now").mockReturnValue(now);
  const refresh = async (seconds: number) => {
    clock.mockReturnValue(now + seconds * 1000);
    await act(async () => { await client.refetchQueries({ queryKey: key }); });
  };
  try {
    navigation.view = "modules";
    await act(async () => root.render(<StrictMode><QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider></StrictMode>));
    await waitForWorkspace(() => expect(host.querySelector("[role=status] h2")?.textContent).toBe("Ждём свободную среду"));
    await refresh(8);
    expect(install).not.toHaveBeenCalled();
    await refresh(32);
    await waitForWorkspace(() => {
      expect(install).toHaveBeenCalledExactlyOnceWith(project.id);
      expect(host.querySelector("[role=alert]")).toBeTruthy();
    });
    await refresh(40);
    expect(install).toHaveBeenCalledTimes(1);
    await refresh(64);
    await waitForWorkspace(() => expect(host.querySelector("nav[aria-label='Этапы настройки приложения']")).toBeTruthy());
    status.mockResolvedValue({ ...project, state: "ready" });
    await refresh(100);
    expect(install).toHaveBeenCalledTimes(2);
  } finally {
    clock.mockRestore();
    await act(async () => root.unmount());
    client.clear();
    sessionStorage.removeItem(`yleum:max:module-install-resumed:${project.id}`);
  }
});

it("shows a manual retry in the saved project after an actual failed installation", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "failed-shop", name: "Магазин одежды", state: "failed", snapshot_id: "existing-package",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleProjectQueryKey(project.id), { ...project, state: "interrupted" });
  vi.mocked(getModuleProject).mockReset().mockResolvedValue(project);
  const install = vi.mocked(installModuleProject).mockReset().mockResolvedValueOnce({ ...project, state: "preparing" });
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider>));
    await waitForWorkspace(() => {
      expect(host.querySelector("h1")?.textContent).toBe(project.name);
      expect(host.querySelector("[role=status] h2")?.textContent).toBe("Установка не завершилась");
      expect(host.querySelector("button")?.textContent).toBe("Повторить установку");
    });
    expect(install).not.toHaveBeenCalled();

    await act(async () => {
      const retry = host.querySelector("button");
      retry?.click();
      retry?.click();
    });
    await waitForWorkspace(() => expect(host.querySelector("[role=status] h2")?.textContent).toBe("Устанавливаем модули"));
    expect(install).toHaveBeenCalledExactlyOnceWith(project.id);
    expect(host.querySelector('nav[aria-label="Этапы настройки приложения"]')).toBeNull();
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});

it("keeps installed appearance drafts separate until save and applies the saved catalog tokens to the app view", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "appearance", name: "Кафе", state: "ready", snapshot_id: "appearance-snapshot",
    composition: { preset: "cafe", modules: ["catalog", "booking"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleProjectQueryKey(project.id), project);
  client.setQueryData(moduleInterfaceQuery(project).queryKey, { snapshot_id: project.snapshot_id, editable: true, design: { roles: {} } });
  client.setQueryData(moduleAppearanceCatalogQuery().queryKey, testAppearanceCatalog);
  const themeKey = moduleThemeQuery(project.id).queryKey;
  const initial: ModuleThemeState = {
    version: 3, supports_catalog: false,
    theme: { accent: "#345642", surface: "#eee5dc", radius: 8, font: "system" },
  };
  const fresh: ModuleThemeState = {
    ...initial, supports_catalog: true, catalog_status: "supported", theme: { ...initial.theme, legacy: "none" },
  };
  client.setQueryData(themeKey, initial);
  const catalog = vi.mocked(getModuleCatalog);
  catalog.mockResolvedValue({ items: [], next_cursor: null });
  const save = vi.mocked(saveModuleTheme);
  save.mockImplementation(async (_, input) => ({ theme: input.theme, version: 4 }));
  const retryTheme = vi.fn(async (_url: string, _init?: RequestInit) => Response.json(fresh));
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => url === "/api/billing/design-allowance" ?
    Response.json({ plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime", resets_at: null })
    : retryTheme(url, init));
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const render = async (view: string) => {
    navigation.view = view;
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider>));
  };
  const preview = () => host.querySelector<HTMLElement>("[data-preview-layout]");
  const click = async (name: string) => {
    const item = [...host.querySelectorAll("button")].find(node => node.textContent === name);
    expect(item).toBeDefined();
    await act(async () => item?.click());
  };
  const choose = async (id: string) => {
    const radio = host.querySelector<HTMLInputElement>(`input[type=radio][value="${id}"]`);
    expect(radio).not.toBeNull();
    await act(async () => radio?.click());
  };

  try {
    await render("appearance");
    expect(host.querySelector('[data-step="appearance"] a[href$="view=modules"]')?.textContent).toBe("К обновлению модулей");
    expect(host.querySelector("input[type=color]")).not.toBeNull();
    expect(preview()?.style.getPropertyValue("--preview-accent")).toBe("#345642");
    const unavailable = { ...initial, catalog_status: "unavailable", theme: { ...initial.theme, palette_id: "graphite", legacy: "none" } };
    await act(async () => { client.setQueryData(themeKey, unavailable); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("[role=alert]")?.textContent).toBe("Каталог оформления временно недоступен.");
      expect(host.querySelector("input[type=color]")).toBeNull();
    });
    await click("Повторить проверку");
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector('input[value="graphite"]')).not.toBeNull();
    });
    const manual = host.querySelector("input[type=color]")?.closest("details");
    expect(manual?.querySelector("summary")?.textContent).toBe("Ручные настройки");
    expect(manual?.querySelector("textarea")).toBeNull();
    const designChat = [...host.querySelectorAll("a")].find(link => link.textContent?.includes("Доработать дизайн с ИИ"));
    expect(designChat?.getAttribute("href")).toBe("/max/modules/appearance?view=app&section=interface");
    expect(retryTheme).toHaveBeenCalledExactlyOnceWith(`/api/max/module-projects/${project.id}/theme`, expect.any(Object));
    expect(preview()?.style.getPropertyValue("--preview-accent")).toBe("");
    expect(preview()?.style.getPropertyValue("--preview-heading-font")).toBe("");
    await choose("graphite");
    expect(preview()?.style.getPropertyValue("--preview-heading-font")).toBe("");
    await choose("manrope");
    expect(preview()?.dataset.previewPalette).toBe("graphite");
    expect(preview()?.dataset.previewTypography).toBe("manrope");
    expect(client.getQueryData<ModuleThemeState>(themeKey)?.theme.palette_id).toBeUndefined();
    await click("Отменить изменения");
    expect(preview()?.dataset.previewPalette).toBeUndefined();
    expect(preview()?.dataset.previewTypography).toBeUndefined();
    await choose("graphite");
    await choose("manrope");
    const aborted = vi.fn();
    let reply: (value: ModuleThemeState) => void = () => {};
    const stale = new Promise<ModuleThemeState>(resolve => { reply = resolve; });
    void client.fetchQuery({ queryKey: themeKey, staleTime: 0, queryFn: ({ signal }) => {
      signal.addEventListener("abort", aborted);
      return stale;
    } }).catch(() => undefined);
    await click("Сохранить оформление");
    expect(save).toHaveBeenCalledExactlyOnceWith(project.id, {
      version: 3,
      theme: { ...fresh.theme, palette_id: "graphite", typography_id: "manrope" },
    });
    expect(aborted).toHaveBeenCalledOnce();
    await act(async () => reply(initial));
    expect(client.getQueryData<ModuleThemeState>(themeKey)?.version).toBe(4);
    expect(host.textContent).toContain("Оформление сохранено.");
    expect(host.querySelector<HTMLInputElement>('input[value="graphite"]')?.checked).toBe(true);
    await render("app");
    expect(host.querySelectorAll("[data-preview-layout]")).toHaveLength(1);
    expect(preview()?.dataset.previewLayout).toBe("project");
    expect(preview()?.dataset.previewPalette).toBe("graphite");
    expect(preview()?.style.getPropertyValue("--preview-background")).toBe("#E5F8AD");
    expect(preview()?.style.getPropertyValue("--preview-body-font")).toContain("Yleum Module Manrope");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    document.head.querySelector(`link[href$="${testAppearanceCatalog.font_stylesheet}"]`)?.remove();
    client.clear();
    navigation.view = "";
    catalog.mockReset();
    save.mockReset();
    vi.unstubAllGlobals();
  }
});

it("shows all three roles and opens a draft cabinet only after verifying that the project is unpublished", async () => {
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
  vi.mocked(getLiveManagement).mockResolvedValue({
    state: "not_published", admin_count: null, max_url: null, publication_id: null, public_url: null,
  });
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
    await vi.waitFor(() => expect([...screens[2].querySelectorAll("a")].find(link => link.textContent === "Добавить первую позицию")
      ?.getAttribute("href")).toBe("/max/modules/live-cafe?view=operations&section=catalog"));
    expect(screens[0].textContent).toContain("Столик на двоих");
    expect(screens[0].querySelector('nav button:nth-child(2)')?.textContent).toBe("Корзина");
    expect(host.textContent).not.toContain("Не применено");
    expect(host.querySelector<HTMLElement>("[data-project-preview=true]")?.style.getPropertyValue("--preview-accent")).toBe("#345642");
    expect(host.querySelector("iframe")).toBeNull();
    expect(request).not.toHaveBeenCalled();
    expect(screens[0].querySelector("nav")?.textContent).not.toContain("Ещё");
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
    navigation.section = "team";
    await act(async () => render());
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("button")?.textContent).toBe("Повторить подключение");
    });
    expect(request).toHaveBeenCalledExactlyOnceWith(project.id);
    expect(host.textContent).toContain("Черновик.");
    await act(async () => { host.querySelector("button")?.click(); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.textContent).toContain("Подключаем кабинет");
      expect(host.querySelector("button")).toBeNull();
    });
    const bootstrapUrl = "https://example.test/api/omnia/preview-session?signature=test";
    await act(async () => connect({ url: bootstrapUrl, expires_at: "2027-01-01T10:00:00Z" }));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("iframe")?.getAttribute("src")).toBe(bootstrapUrl);
    });
    const frame = host.querySelector("iframe")!;
    expect(frame.title).toBe("Кабинет администратора");
    await act(async () => frame.dispatchEvent(new Event("load")));
    expect(frame.src).toBe("https://example.test/?section=team#module-team");
    expect(frame.style.visibility).toBe("hidden");
    await act(async () => frame.dispatchEvent(new Event("load")));
    expect(frame.style.visibility).toBe("visible");
    expect(request).toHaveBeenCalledTimes(2);

    expect(host.querySelector('a[href$="section=catalog"]')).not.toBeNull();
    expect(host.querySelector('a[href$="section=today"]')).not.toBeNull();
    navigation.section = "";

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
