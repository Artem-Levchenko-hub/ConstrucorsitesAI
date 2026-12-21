import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { beforeEach, expect, it, vi } from "vitest";
import {
  actOnModuleUpdate, getModuleCatalog, getModuleDesignProgress, getModuleInterface, getModuleUpdate, moduleInterfaceQuery, moduleThemeQuery,
  prepareModuleInterface, suggestModuleInterface, type ModuleInterfaceChoice, type ModuleInterfaceDesign, type ModuleInterfaceState,
  type ModuleProject,
} from "@/lib/api/max-module-projects";
import { saveModuleInterfaceBrief } from "@/lib/max-composer";
import { ApiError } from "@/lib/api/client";
import { designAllowanceQuery } from "@/lib/api/design-allowance";
import { MaxModuleInterfaceEditor } from "./MaxModuleInterfaceEditor";

vi.mock("@/lib/api/max-module-projects", async importOriginal => {
  const actual = await importOriginal<typeof import("@/lib/api/max-module-projects")>();
  const getInterface = vi.fn<typeof actual.getModuleInterface>();
  return {
    ...actual,
    getModuleInterface: getInterface,
    moduleInterfaceQuery: (project: ModuleProject) => ({ ...actual.moduleInterfaceQuery(project),
      queryFn: ({ signal }: { signal: AbortSignal }) => getInterface(project.id, signal),
    }),
    getModuleUpdate: vi.fn(),
    getModuleCatalog: vi.fn(),
    getModuleDesignProgress: vi.fn(),
    actOnModuleUpdate: vi.fn(),
    prepareModuleInterface: vi.fn(),
    suggestModuleInterface: vi.fn(),
  };
});

beforeEach(() => {
  // A failed assertion must not leave a queued API reply for the next project.
  vi.resetAllMocks();
  vi.mocked(getModuleDesignProgress).mockResolvedValue({ stage: null });
  vi.mocked(getModuleCatalog).mockResolvedValue({ items: [], next_cursor: null });
});

it.each([
  ["completed", "Обновление применено."],
  ["cancelled", "Обновление отменено."],
  ["failed", "Подготовку можно запустить снова."],
])("hides a previous %s result when checking a new design", async (state, message) => {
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
  client.setQueryData(["max-module-interface-update", project.id], { id: "earlier", state });
  vi.mocked(suggestModuleInterface).mockResolvedValueOnce(design);
  const prepare = vi.mocked(prepareModuleInterface);
  prepare.mockResolvedValueOnce({ id: "op", state: "ready", can_apply: true, can_cancel: true,
    report: { revision: 1 } } as Awaited<ReturnType<typeof prepareModuleInterface>>);
  const apply = vi.mocked(actOnModuleUpdate);
  const host = document.createElement("div");
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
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
    expect(button("Предложить 2 идеи")).toBeUndefined();
    expect(button("Предложить интерфейс")?.disabled).toBe(false);
    expect(host.textContent).toContain(message);
    expect(host.textContent).toContain("ИИ-правок доступно 1 из 1");
    quota.mockResolvedValue({ ...allowance, remaining: 0, used: 1 });
    await act(async () => button("Предложить интерфейс")?.click());
    expect(suggestModuleInterface).toHaveBeenCalledExactlyOnceWith(project.id, {
      brief, expected_snapshot_id: project.snapshot_id, request_id: expect.any(String), chat: { role: "customer", section: "catalog" },
    });
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain("Меню кофейни"));
    });
    const candidate = host.querySelector('[data-interface-review] [data-visual-navigation]');
    expect([...candidate!.querySelectorAll("button")].slice(0, 3).map(node => node.textContent)).toEqual([
      "Меню", "Корзина", "Столики",
    ]);
    expect(button("Применить интерфейс")).toBeUndefined();
    expect(host.textContent).toContain("ИИ-правок доступно 0 из 1");
    expect(button("Предложить интерфейс")?.disabled).toBe(true);
    expect(host.querySelector("textarea")?.value).toBe("");
    expect(prepare).not.toHaveBeenCalled();
    expect(host.textContent).not.toContain("Обновление применено.");
    expect(host.textContent).not.toContain("Обновление отменено.");
    expect(host.textContent).not.toContain("Подготовку можно запустить снова.");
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

it("uses the project catalog in a single live phone without substituting demo items for an empty catalog", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", state: "ready", name: "Пекарня", snapshot_id: "version",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData<ModuleInterfaceState>(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: "version", editable: true, supports_visual_design: true, design: { roles: {} },
    prepared_snapshot_id: "checked",
    prepared_design: { roles: { customer: { visual_style: "poster" } } },
  });
  client.setQueryData(["max-module-interface-update", project.id], { id: "poster", source_snapshot_id: "checked", state: "ready" });
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({
    plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime", resets_at: null,
  });
  const catalog = vi.mocked(getModuleCatalog);
  const host = document.createElement("div");
  const root = createRoot(host);
  const screens = () => [...host.querySelectorAll("[data-interface-review]")].map(node => node.textContent);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(screens()).toEqual([expect.stringContaining("Меню пока пусто")]);
    });
    expect(host.textContent).not.toContain("Капучино");
    expect(catalog).toHaveBeenCalledTimes(1);
    catalog.mockResolvedValueOnce({ items: [
      { id: "brioche", name: "Бриошь с инжиром", description: "", price_minor: 32350, in_stock: 2 },
    ], next_cursor: null });
    await act(async () => { await client.invalidateQueries({ queryKey: ["max-module-catalog", project.id] }); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(screens()).toHaveLength(1);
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
  const catalog = vi.mocked(getModuleCatalog);
  const ready = {
    id: "poster", source_snapshot_id: "checked-poster", state: "ready", can_apply: true, can_cancel: true, report: { revision: 1 },
  } as Awaited<ReturnType<typeof prepareModuleInterface>>;
  const prepare = vi.mocked(prepareModuleInterface).mockClear();
  let finishStatus!: () => void;
  if (lostResponse) {
    prepare.mockRejectedValueOnce(new Error("Connection lost"));
    vi.mocked(getModuleUpdate).mockReturnValueOnce(new Promise(resolve => {
      finishStatus = () => resolve(ready);
    }));
    vi.mocked(getModuleInterface).mockResolvedValueOnce({
      snapshot_id: project.snapshot_id!, editable: true, supports_visual_design: true, design: { roles: {} },
      prepared_snapshot_id: ready.source_snapshot_id,
      prepared_design: { roles: { customer: { primary: landing === "menu" ? null : "catalog", visual_style: "poster" } } },
    });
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

it("gets two ideas with one explicit request, opens them without another submission, and applies the second", async () => {
  const project: ModuleProject = {
    id: "cafe-ideas", state: "ready", name: "Кафе бариста", snapshot_id: "ideas-snapshot",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking"], integrations: [] },
  };
  vi.mocked(getModuleCatalog).mockResolvedValueOnce({ items: [
    { id: "item", name: "Чай", description: "Частный текст", price_minor: 22000, in_stock: 2 },
  ], next_cursor: null });
  const choices: ModuleInterfaceChoice[] = [{
    title: "Плакат кофейни", design: { roles: { customer: { primary: "catalog", visual_style: "poster" } } },
  }, {
    title: "Секрет бариста", design: { roles: { customer: {
      primary: "booking", primary_label: "К столикам", home_title: "Шляпа бариста",
      primary_art: { shapes: [{ kind: "path", d: "M25 120 H95 L112 38 H208 L225 120 H295 V139 H25Z", color: "#573b88" }] },
    } } },
  }];
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: project.snapshot_id, editable: true, supports_frontend: true, supports_visual_design: true, design: { roles: {} },
  });
  client.setQueryData(["max-module-interface-update", project.id], null);
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  const allowance = { plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime" as const, resets_at: null };
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(allowance);
  client.setQueryData(designAllowanceQuery.queryKey, allowance);
  const suggest = vi.mocked(suggestModuleInterface).mockImplementationOnce(async () => {
    quota.mockResolvedValue({ ...allowance, remaining: 0, used: 1 });
    return { choices };
  });
  const progress = vi.mocked(getModuleDesignProgress).mockClear();
  const prepare = vi.mocked(prepareModuleInterface).mockClear().mockRejectedValueOnce(new Error("Connection lost"));
  const ready = { id: "checked-second", source_snapshot_id: "snapshot-second", state: "ready", can_apply: true, can_cancel: true,
    report: { revision: 1 },
  } as Awaited<ReturnType<typeof prepareModuleInterface>>;
  let recover!: () => void;
  vi.mocked(getModuleUpdate).mockReturnValueOnce(new Promise(resolve => { recover = () => resolve(ready); }));
  vi.mocked(getModuleInterface).mockResolvedValueOnce({
    snapshot_id: project.snapshot_id!, editable: true, supports_visual_design: true, design: { roles: {} },
    prepared_snapshot_id: ready.source_snapshot_id, prepared_design: choices[1].design,
  });
  const apply = vi.mocked(actOnModuleUpdate).mockClear().mockResolvedValueOnce({ ...ready, state: "completed" });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const view = <QueryClientProvider client={client}><MaxModuleInterfaceEditor project={project} /></QueryClientProvider>;
  const button = (label: string) => [...host.querySelectorAll("button")].find(node => node.textContent === label);
  async function click(label: string) {
    expect(button(label)?.disabled, label).toBe(false);
    await act(async () => button(label)!.click());
  }
  const wait = async (check: () => void) => vi.waitFor(async () => { await act(async () => {}); check(); });
  try {
    await act(async () => root.render(view));
    expect(host.querySelector("textarea")?.value).toBe("");
    expect(button("Предложить интерфейс")?.disabled).toBe(true);
    const brief = host.querySelector("textarea")!;
    for (const preset of ["Бутик", "Журнал", "Сервис"]) expect(button(preset)).toBeUndefined();
    expect(button("С нуля")?.getAttribute("aria-pressed")).toBe("true");
    for (const label of ["Дизайн с нуля", "Только этот экран"]) {
      await click(label);
      expect(document.activeElement).toBe(brief);
      expect(brief.value).toContain(label === "Дизайн с нуля" ? "для всех ролей" : "только этого экрана");
      expect(brief.value).not.toMatch(/бутик|журнал|сервис|колонк|«Каталог»/i);
      expect(suggest).not.toHaveBeenCalled();
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(brief, "");
        brief.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    expect(suggest).not.toHaveBeenCalled();
    expect(button("Свободная вёрстка")?.getAttribute("aria-pressed")).toBe("true");
    await click("Точечная правка");
    expect(button("Свободная вёрстка")?.getAttribute("aria-pressed")).toBe("false");
    await click("Свободная вёрстка");
    expect(button("С нуля")?.getAttribute("aria-pressed")).toBe("false");
    await click("С нуля");
    expect(button("С нуля")?.getAttribute("aria-pressed")).toBe("true");
    await click("Предложить 2 идеи");
    await wait(() => expect(button(choices[0].title)?.getAttribute("aria-pressed")).toBe("true"));
    await wait(() => expect(host.textContent).toContain("ИИ-правок доступно 0 из 1"));
    expect(suggest).toHaveBeenCalledExactlyOnceWith(project.id, {
      brief: expect.stringContaining("две разные идеи"), expected_snapshot_id: project.snapshot_id, request_id: expect.any(String),
      ideas: true, chat: {
        role: "customer", section: "catalog", generate_frontend: true, fresh_start: true,
        catalog_hint: { sample_size: 1, photos: 0, services: 0, longest_name: 3, longest_price: 5 },
      },
    });
    expect(button("Точечная правка")?.getAttribute("aria-pressed")).toBe("true");
    await click("Сначала обложка");
    expect(JSON.parse(sessionStorage.getItem(`yleum:interface-choice:${project.id}:${project.snapshot_id}`)!)).toEqual({
      requestId: suggest.mock.calls[0][1].request_id, index: 0, firstScreen: "cover",
    });
    await click(choices[1].title);
    expect(host.querySelectorAll("[data-interface-review]")).toHaveLength(1);
    expect(host.querySelector('[data-interface-review] h2')?.textContent).toBe(choices[1].title);
    await click("Сейчас");
    expect(host.querySelector('button[data-visual-primary] [data-action-art]')).toBeNull();
    expect(button("Проверить сборку")).toBeUndefined();
    await click("Предложение");
    expect(host.querySelector('button[data-visual-primary] [data-action-art] path')).toBeTruthy();
    await click("К столикам");
    expect(host.querySelector('[data-interface-review] [data-sheet="booking"]')).toBeTruthy();
    await click(choices[0].title);
    expect(button("Сразу меню")?.getAttribute("aria-pressed")).toBe("true");
    await click(choices[1].title);
    const calls = progress.mock.calls.length;
    await click("Закрыть предложение");
    await click("Открыть последние идеи");
    expect(button(choices[1].title)?.getAttribute("aria-pressed")).toBe("true");
    expect(progress).toHaveBeenCalledTimes(calls);
    await act(async () => root.render(null));
    await act(async () => root.render(view));
    expect(suggest).toHaveBeenCalledOnce();
    progress.mockResolvedValueOnce({ stage: "ready", result_json: JSON.stringify({ choices }) });
    await click("Открыть последние идеи");
    await wait(() => expect(button(choices[1].title)?.getAttribute("aria-pressed")).toBe("true"));
    expect(prepare).not.toHaveBeenCalled();
    await click("Проверить сборку");
    expect(prepare).toHaveBeenCalledExactlyOnceWith(project.id, {
      design: choices[1].design, expected_snapshot_id: project.snapshot_id, request_id: expect.any(String),
    });
    await wait(() => {
      expect(button(choices[0].title)?.disabled).toBe(true);
      expect(button("Начинаем проверку…")?.disabled).toBe(true);
    });
    expect(apply).not.toHaveBeenCalled();
    await act(async () => recover());
    await wait(() => expect(button("Применить интерфейс")?.disabled).toBe(false));
    await click("Применить интерфейс");
    expect(apply).toHaveBeenCalledExactlyOnceWith(project.id, ready, "apply");
    expect(suggest).toHaveBeenCalledOnce();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    quota.mockRestore();
    sessionStorage.clear();
  }
});

it("continues the visible phone, keeps the cover, and retries only the same design and role", async () => {
  const project: ModuleProject = {
    id: "cafe-chat", state: "ready", name: "Кафе", snapshot_id: "chat-snapshot",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  client.setQueryData(moduleInterfaceQuery(project).queryKey, {
    snapshot_id: project.snapshot_id, editable: true, supports_visual_design: true, design: { roles: {} },
  });
  client.setQueryData(["max-module-interface-update", project.id], null);
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  const allowance = { plan_code: "pro", limit: 10, remaining: 8, used: 2, reserved: 0, period: "subscription" as const, resets_at: null };
  client.setQueryData(designAllowanceQuery.queryKey, allowance);
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(allowance);
  const cover: ModuleInterfaceDesign = { roles: { customer: { primary: "catalog", visual_style: "poster" } } };
  const blue: ModuleInterfaceDesign = { roles: { customer: { ...cover.roles.customer, direction: { accent: "#2145AA" } } } };
  const suggest = vi.mocked(suggestModuleInterface).mockClear()
    .mockResolvedValueOnce({ ...cover, explanation: "Крупная кнопка сразу ведёт в меню.",
      visual_check: { status: "improved", screens: 2, total: 2, comment: "Уместил подпись на узком экране." },
    })
    .mockResolvedValueOnce({ choices: [
      { title: "Тонкая рамка", design: { roles: { customer: { ...cover.roles.customer, direction: { stroke: 1 } } } } },
      { title: "Синий плакат", design: blue, explanation: "Акцент на меню." },
    ] })
    .mockRejectedValueOnce(new Error("Нет ответа"))
    .mockResolvedValueOnce({ roles: { staff: { home_title: "Смена" } } });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const button = (label: string) => [...host.querySelectorAll("button")].find(node => node.textContent === label);
  const wait = (check: () => void) => vi.waitFor(async () => { await act(async () => {}); check(); });
  const click = async (label: string) => {
    await wait(() => expect(button(label)?.disabled, label).toBe(false));
    await act(async () => button(label)!.click());
  };
  const type = async (value: string) => act(async () => {
    const field = host.querySelector("textarea")!;
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    await type("Сделай плакат");
    await click("Предложить интерфейс");
    await click("Сначала обложка");
    await type("Только синий акцент");
    await click("Предложить 2 идеи");
    await click("Синий плакат");
    await wait(() => expect(host.textContent).toContain("Акцент на меню."));
    expect(host.textContent).toContain("Крупная кнопка сразу ведёт в меню.");
    expect(host.textContent).toContain("Браузер повторно проверил результат.");
    expect(host.textContent).toContain("Уместил подпись на узком экране.");
    expect(host.textContent).toContain("2 из 2 · 320 и 390 px");
    expect(suggest.mock.calls[1][1].chat).toEqual({ role: "customer", base: cover });
    expect(button("Сначала обложка")?.getAttribute("aria-pressed")).toBe("true");
    await click("Открыть меню");
    await type("Увеличь заголовок");
    await click("Предложить интерфейс");
    await wait(() => expect(button("Повторить запрос")?.disabled).toBe(false));
    expect(suggest.mock.calls[2][1].chat).toEqual({ role: "customer", section: "catalog", base: blue });
    await click("Сейчас");
    const roleMenu = host.querySelector<HTMLButtonElement>('button[aria-label^="Чей экран показать"]')!;
    await act(async () => {
      roleMenu.focus();
      roleMenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    });
    const choice = [...document.querySelectorAll<HTMLElement>('[role="menuitemradio"]')]
      .find(item => item.textContent?.trim() === "Сотрудник");
    expect(choice).toBeTruthy();
    await act(async () => choice?.click());
    await wait(() => expect(document.activeElement).toBe(roleMenu));
    expect(roleMenu.textContent?.trim()).toBe("Сотрудник");
    expect(button("Повторить предыдущий запрос")).toBeDefined();
    await click("Предложить интерфейс");
    const fresh = suggest.mock.calls[3][1];
    expect(fresh.request_id).not.toBe(suggest.mock.calls[2][1].request_id);
    expect(fresh.chat?.role).toBe("staff");
    expect(fresh.chat?.base).toBeUndefined();
    await wait(() => expect(host.textContent).toContain("Смена"));
    expect(host.querySelectorAll("[data-interface-review]")).toHaveLength(1);

    const expand = host.querySelector<HTMLButtonElement>('button[aria-label="Увеличить превью"]')!;
    const mobile = button("Превью")!;
    let desktopWidth = 40;
    let mobileWidth = 0;
    Object.defineProperty(expand, "offsetWidth", { get: () => desktopWidth });
    Object.defineProperty(mobile, "offsetWidth", { get: () => mobileWidth });
    await act(async () => expand.click());
    const dialog = host.querySelector('aside[role="dialog"]')!;
    expect(dialog.contains(document.activeElement)).toBe(true);
    await act(async () => {
      roleMenu.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
    });
    const expandedMenu = dialog.querySelector('[role="menu"]');
    expect(expandedMenu).toBeTruthy();
    // Close the preview before the menu's deferred focus restoration runs.
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
    await act(async () => expandedMenu?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })));
    expect(dialog.querySelector('[role="menu"]')).toBeNull();
    expect(host.querySelector('aside[role="dialog"]')).toBe(dialog);
    desktopWidth = 0;
    mobileWidth = 52;
    await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })));
    expect(host.querySelector('aside[role="dialog"]')).toBeNull();
    expect(document.activeElement).toBe(mobile);
    await act(async () => { vi.advanceTimersByTime(0); });
    expect(document.activeElement).toBe(mobile);
  } finally {
    vi.useRealTimers();
    await act(async () => root.unmount());
    host.remove();
    client.clear();
    quota.mockRestore();
    saveModuleInterfaceBrief(project.id, "");
    sessionStorage.clear();
  }
});

it("keeps apply hidden when another tab owns the prepared operation until its source design is verified", async () => {
  const project: ModuleProject = {
    id: "two-tab-cafe", state: "ready", name: "Кафе", snapshot_id: "base",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const local: ModuleInterfaceDesign = { roles: { customer: { home_title: "Обложка этой вкладки", primary: "catalog" } } };
  const other: ModuleInterfaceDesign = { roles: { customer: { home_title: "Обложка другой вкладки", primary: "catalog" } } };
  const stale: ModuleInterfaceState = {
    snapshot_id: "base", editable: true, supports_visual_design: true, design: { roles: {} },
    prepared_snapshot_id: "stale-candidate", prepared_design: local,
  };
  const ready = { id: "check-other", source_snapshot_id: "other-candidate", state: "ready", can_apply: true, can_cancel: true,
    report: { revision: 1 },
  } as Awaited<ReturnType<typeof prepareModuleInterface>>;
  const allowance = { plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime" as const, resets_at: null };
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(allowance);
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(moduleInterfaceQuery(project).queryKey, stale);
  client.setQueryData(["max-module-interface-update", project.id], null);
  client.setQueryData(designAllowanceQuery.queryKey, allowance);
  client.setQueryData(moduleThemeQuery(project.id).queryKey, { theme: {} });
  vi.mocked(suggestModuleInterface).mockResolvedValueOnce({ choices: [
    { title: "Идея A", design: local }, { title: "Другая идея A", design: { roles: {} } },
  ] });
  const prepare = vi.mocked(prepareModuleInterface).mockClear()
    .mockRejectedValueOnce(new ApiError(409, { code: "conflict", message: "Проверка уже запущена" }));
  vi.mocked(getModuleUpdate).mockResolvedValueOnce(ready).mockResolvedValueOnce(ready);
  const fetchDesign = vi.mocked(getModuleInterface).mockClear().mockResolvedValueOnce(stale)
    .mockResolvedValueOnce({ ...stale, prepared_snapshot_id: ready.source_snapshot_id, prepared_design: other });
  const apply = vi.mocked(actOnModuleUpdate).mockClear().mockResolvedValueOnce({ ...ready, state: "completed" });
  const host = document.createElement("div");
  const root = createRoot(host);
  const button = (label: string) => [...host.querySelectorAll("button")].find(node => node.textContent === label);
  const wait = async (check: () => void) => vi.waitFor(async () => { await act(async () => {}); check(); });
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleInterfaceEditor project={project} />
    </QueryClientProvider>));
    await act(async () => button("Предложить 2 идеи")!.click());
    await wait(() => expect(host.textContent).toContain("Обложка этой вкладки"));
    await act(async () => button("Проверить сборку")!.click());
    await wait(() => expect(button("Обновить состояние интерфейса")?.disabled).toBe(false));
    expect(prepare).toHaveBeenCalledExactlyOnceWith(project.id, expect.objectContaining({ design: local }));
    expect(fetchDesign).toHaveBeenCalledTimes(1);
    expect(button("Отменить подготовку")?.disabled).toBe(false);
    expect(button("Применить интерфейс")).toBeUndefined();
    expect(host.textContent).not.toContain("Обложка этой вкладки");
    expect(host.textContent).not.toContain("Идея A");
    expect(apply).not.toHaveBeenCalled();
    await act(async () => button("Обновить состояние интерфейса")!.click());
    await wait(() => expect(button("Применить интерфейс")?.disabled).toBe(false));
    expect(fetchDesign).toHaveBeenCalledTimes(2);
    expect(host.textContent).toContain("Обложка другой вкладки");
    expect(host.textContent).not.toContain("Обложка этой вкладки");
    await act(async () => button("Применить интерфейс")!.click());
    expect(apply).toHaveBeenCalledExactlyOnceWith(project.id, ready, "apply");
  } finally {
    await act(async () => root.unmount());
    client.clear();
    quota.mockRestore();
    sessionStorage.clear();
  }
});
