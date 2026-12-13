import { act, StrictMode } from "react";
import { createRoot, type Root } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MaxStudio } from "@/components/max/MaxStudio";
import { LearningProvider } from "@/components/learning/LearningProvider";
import { ProductLearning } from "@/components/learning/ProductLearning";
import { saveLandingPrompt } from "@/lib/landing-prompt";
import { emptyMaxProjectDraft, readMaxProjectDraft, startMaxProjectDraft } from "@/lib/max-project-draft";
import { deleteModuleDraft, emptyModuleDraft, isCompletedModuleDraft, moduleDraftKey, readModuleStorage, saveModuleDraft } from "@/lib/max-module-draft";
import type { Project } from "@/lib/api/types";

const mocks = vi.hoisted(() => ({ list: vi.fn(), create: vi.fn(), remove: vi.fn(), save: vi.fn(), push: vi.fn(), readiness: vi.fn(), integrations: vi.fn(), connect: vi.fn(), quota: {
  limited: false, remaining: null as number | null, initials: null as number | null,
  edits: null as number | null, exhausted: false, initialExhausted: false, refresh: vi.fn(),
} }));
vi.mock("@/hooks/useOwnerChatQuota", () => ({ useOwnerChatQuota: () => mocks.quota }));
vi.mock("@/lib/api/projects", () => ({ listProjects: mocks.list, createProject: mocks.create, deleteProject: mocks.remove }));
vi.mock("@/lib/api/max-studio", () => ({ saveMaxProjectConfig: mocks.save, getMaxReadiness: mocks.readiness }));
vi.mock("@/lib/api/app-integrations", () => ({ getIntegrationCatalog: mocks.integrations, connectAppIntegration: mocks.connect }));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }), usePathname: () => "/max", useSearchParams: () => new URLSearchParams() }));
vi.mock("@/app/(auth)/actions", () => ({ logoutAction: async () => {} }));
vi.mock("sonner", () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }));

const project: Project = { id: "coffee", owner_id: "owner", name: "Кофе рядом", slug: "coffee", template: "max_miniapp", current_snapshot_id: null, created_at: "2026-09-01T12:00:00Z", updated_at: "2026-09-01T12:00:00Z" };
let root: Root;
let container: HTMLDivElement;
let client: QueryClient;
let manualFrames = false;
async function flushHydration() { if (!manualFrames) await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)); }); }
async function chooseScenario(label: string) {
  const choice = (name: string) => [...document.querySelectorAll<HTMLButtonElement>(".max-wizard-option")].find(b => b.querySelector("span")?.textContent?.startsWith(name))!;
  await act(async () => choice(label).click());
  if (label !== "Своя идея" && choice("Своя идея").getAttribute("aria-pressed") === "true") await act(async () => choice("Своя идея").click());
}
const button = (name: string) => [...document.querySelectorAll("button")].find(b => b.textContent?.trim() === name || b.getAttribute("aria-label") === name)!;
const link = (name: string) => [...container.querySelectorAll("a")].find(a => a.textContent?.trim() === name || a.getAttribute("aria-label") === name);
async function click(name: string) { expect(button(name), `button ${name}`).toBeTruthy(); await act(async () => { button(name).click(); }); }
async function change(selector: string, value: string) {
  const input = document.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
  expect(input).toBeTruthy();
  await act(async () => {
    Object.getOwnPropertyDescriptor(input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, "value")!.set!.call(input, value);
    input.dispatchEvent(new Event("input", { bubbles: true }));
  });
}
async function settle(check: () => void) { await act(async () => { await vi.waitFor(check); }); }
async function render(openCodeDemo = false) {
  await act(async () => {
    root.render(<QueryClientProvider client={client}>
      <MaxStudio email="owner@example.ru" openCodeDemo={openCodeDemo} />
    </QueryClientProvider>);
  });
  await flushHydration();
}
async function openLegacyDraft() {
  const control = container.querySelector<HTMLButtonElement>("[data-project-draft] button");
  expect(control).not.toBeNull();
  await act(async () => control?.click());
}
async function openWizard() {
  expect(startMaxProjectDraft("owner@example.ru", emptyMaxProjectDraft())).toBe(true);
  await render();
  await openLegacyDraft();
  expect(document.querySelector("#max-project-name")).not.toBeNull();
}

beforeEach(() => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  manualFrames = false;
  Object.assign(mocks.quota, { limited: false, remaining: null, initials: null, edits: null, exhausted: false, initialExhausted: false });
  mocks.list.mockResolvedValue([]);
  mocks.readiness.mockResolvedValue({ items: [] });
  mocks.create.mockResolvedValue(project);
  mocks.save.mockResolvedValue({});
  client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  container = document.createElement("div"); document.body.append(container); root = createRoot(container);
});
afterEach(async () => { await act(async () => { root.unmount(); }); container.remove(); client.clear(); sessionStorage.clear(); localStorage.clear(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

async function renderHome(userKey: string, strict = false) {
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ x: 30, y: 100, left: 30, top: 100, width: 336, height: 300, bottom: 400, right: 366, toJSON() {} });
  HTMLElement.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  const home = <QueryClientProvider client={client}><LearningProvider key={userKey} userKey={userKey}><MaxStudio email="owner@example.test" /><ProductLearning userKey={userKey} /></LearningProvider></QueryClientProvider>;
  await act(async () => root.render(strict ? <StrictMode>{home}</StrictMode> : home));
  await flushHydration();
}

function expectNoTraining() {
  expect(document.querySelector("[data-learning-welcome]")).toBeNull();
  expect(document.querySelector(".learning-card")).toBeNull();
  expect(document.querySelector(".learning-spotlight")).toBeNull();
  expect(container.querySelector(".learning-launch")).toBeNull();
}
function expectNoCreation() {
  expect(mocks.create).not.toHaveBeenCalled();
  expect(mocks.save).not.toHaveBeenCalled();
  expect(mocks.connect).not.toHaveBeenCalled();
  expect(mocks.push).not.toHaveBeenCalled();
}
function controlledFrames() {
  manualFrames = true;
  let next = 0;
  const pending = new Map<number, FrameRequestCallback>();
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => { const id = ++next; pending.set(id, callback); return id; });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => { pending.delete(id); });
  return { pending, async flush() {
    const callbacks = [...pending.values()]; pending.clear();
    await act(async () => { for (const callback of callbacks) callback(0); });
  } };
}

it.each(["fresh", "dismissed", "completed"])("links to modular creation for %s learning records without a tour", async status => {
  const userKey = `creation-${status}`;
  const key = `yleum:learning:v1:${userKey}`;
  if (status !== "fresh") localStorage.setItem(key, JSON.stringify({ version: 1, tours: { cabinet: status }, progress: { cabinet: "projects-search" } }));
  const previous = localStorage.getItem(key);
  await renderHome(userKey);
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expectNoTraining();
  expect(link("Создать приложение")?.getAttribute("href")).toBe("/max/modules");
  expect(link("Создать первое приложение")?.getAttribute("href")).toBe("/max/modules");
  expect(button("Продолжить черновик")).toBeUndefined();
  expect(document.querySelector("#max-project-name")).toBeNull();
  expectNoTraining(); expectNoCreation();
  expect(localStorage.getItem(key)).toBe(previous);
});

it("shows an unnamed legacy draft in the list and reopens its answers on demand", async () => {
  expect(startMaxProjectDraft("owner@example.test", { ...emptyMaxProjectDraft(), idea: "Сохранённое описание" })).toBe(true);
  await renderHome("draft-entrance");
  expect(container.querySelector("[data-project-draft]")?.textContent).toContain("Без названия");
  expect(container.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("0");
  expect(document.querySelector("#max-project-name")).toBeNull();
  await openLegacyDraft();
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe("Сохранённое описание");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage full"); });
  await change("#max-project-idea", "Изменённое описание");
  await click("Отмена");
  await openLegacyDraft();
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe("Изменённое описание");
  expectNoTraining(); expectNoCreation();
});

it("consumes the saved landing prompt once under StrictMode and does not create before review", async () => {
  const frames = controlledFrames();
  const prompt = "Приложение моей пекарни с каталогом выпечки";
  saveLandingPrompt(prompt);
  await renderHome("strict-landing-owner", true);
  expect(frames.pending.size).toBe(1);
  expectNoCreation(); expectNoTraining();
  await frames.flush();
  await settle(() => expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(prompt));
  expect(localStorage.getItem("yleum:landing-prompt")).toBeNull();
  expectNoCreation(); expectNoTraining();
  await act(async () => root.render(<></>));
  await renderHome("strict-landing-owner", true);
  await frames.flush();
  expect(document.querySelector("#max-project-idea")).toBeNull();
  await openLegacyDraft();
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(prompt);
  expectNoCreation();
});

it("restores an unconsumed landing prompt when unmounted before its scheduled opening", async () => {
  const frames = controlledFrames();
  const prompt = "Каталог с заявками и моим сохранённым описанием";
  saveLandingPrompt(prompt);
  await renderHome("cancelled-landing-owner");
  expect(frames.pending.size).toBe(1);
  await act(async () => root.render(<></>));
  expect(frames.pending.size).toBe(0);
  expect(JSON.parse(localStorage.getItem("yleum:landing-prompt")!).text).toBe(prompt);
  await renderHome("cancelled-landing-owner");
  await frames.flush();
  await settle(() => expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(prompt));
  expect(localStorage.getItem("yleum:landing-prompt")).toBeNull();
  expectNoTraining(); expectNoCreation();
});

it("keeps an established owner able to create after the last project disappears without writing a learning exemption", async () => {
  mocks.list.mockResolvedValue([project]);
  await renderHome("established-owner");
  await settle(() => expect(container.textContent).toContain("Кофе рядом"));
  expectNoTraining();
  expect(localStorage.getItem("yleum:learning:v1:established-owner")).toBeNull();
  mocks.list.mockResolvedValue([]);
  await act(async () => { await client.invalidateQueries({ queryKey: ["projects"] }); });
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expect(link("Создать первое приложение")?.getAttribute("href")).toBe("/max/modules");
  expectNoTraining(); expectNoCreation();
});

it("ignores old home replay events without changing an open creation draft", async () => {
  localStorage.setItem("yleum:learning:v1:previous-owner", JSON.stringify({ version: 1, tours: { cabinet: "completed" } }));
  await renderHome("previous-owner");
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expect(startMaxProjectDraft("owner@example.test", emptyMaxProjectDraft())).toBe(true);
  await renderHome("current-owner");
  await openLegacyDraft();
  await change("#max-project-name", "Сохранить мой проект");
  for (const userKey of ["previous-owner", "current-owner"]) {
    await act(async () => window.dispatchEvent(new CustomEvent("yleum:learning:open", { detail: { userKey, scope: "product", surface: "preview", trigger: link("Создать приложение") } })));
    expectNoTraining();
    expect(document.querySelector<HTMLInputElement>("#max-project-name")?.value).toBe("Сохранить мой проект");
  }
  expectNoCreation();
});

it("uses account-scoped project queries without showing cached projects from another owner", async () => {
  mocks.list.mockResolvedValueOnce([project]).mockResolvedValue([]);
  await renderHome("first-owner");
  await settle(() => expect(container.textContent).toContain("Кофе рядом"));
  expect(client.getQueryData(["projects", "first-owner"])).toEqual([project]);
  await renderHome("second-owner");
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expect(container.textContent).not.toContain("Кофе рядом");
  expect(client.getQueryData(["projects", "second-owner"])).toEqual([]);
  expect(client.getQueryData(["projects"])).toBeUndefined();
  expect(link("Создать приложение")?.getAttribute("href")).toBe("/max/modules");
  expect(document.querySelector("#max-project-name")).toBeNull();
  expectNoTraining(); expectNoCreation();
});

it.each(["write", "all"])("offers modular creation without training when %s access to local storage is denied", async denied => {
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage unavailable"); });
  if (denied === "all") vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("Storage unavailable"); });
  await renderHome(`storage-denied-${denied}`);
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expect(link("Создать приложение")?.getAttribute("href")).toBe("/max/modules");
  expect(link("Создать первое приложение")?.getAttribute("href")).toBe("/max/modules");
  expectNoTraining(); expectNoCreation();
});

it("preserves quota admission when the owner opens a saved generation draft", async () => {
  Object.assign(mocks.quota, { limited: true, remaining: 0, initials: 0, edits: 0, exhausted: true, initialExhausted: true });
  expect(startMaxProjectDraft("owner@example.test", { ...emptyMaxProjectDraft(), name: "Кофейня", idea: "Меню и предзаказ кофе" })).toBe(true);
  await renderHome("exhausted-owner");
  expect(container.querySelector('nav[aria-label="Режимы студии"]')).toBeNull();
  expect(link("Создать приложение")?.getAttribute("href")).toBe("/max/modules");
  expect(document.querySelector("#max-project-name")).toBeNull();
  await openLegacyDraft();
  expect(document.querySelector<HTMLInputElement>("#max-project-name")?.value).toBe("Кофейня");
  await click("Далее"); await click("Далее"); await click("Далее");
  expect(button("Создать проект").disabled).toBe(true);
  await click("Создать проект");
  await act(async () => button("Создать проект").closest("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true })));
  expectNoTraining(); expectNoCreation();
});
it("keeps search editable with a clear action when no names match", async () => {
  mocks.list.mockResolvedValue([project]);
  await render(); await settle(() => expect(container.textContent).toContain("Кофе рядом"));
  expect(container.textContent).not.toContain("Создать первое приложение");
  await change('input[placeholder="Найти проект"]', "несуществующий");
  expect(container.querySelector('input[placeholder="Найти проект"]')).toBeTruthy();
  expect(container.textContent).toContain("Ничего не найдено");
  expect(container.textContent).not.toContain("Первого приложения ещё нет");
  await click("Сбросить поиск");
  expect(container.textContent).toContain("Кофе рядом");
});

it("distinguishes loading, query failure, retry and a real empty workspace", async () => {
  let reject!: (error: Error) => void;
  mocks.list.mockReturnValueOnce(new Promise((_, fail) => { reject = fail; }));
  await render();
  expect(container.querySelector('[role="status"]')?.textContent).toContain("Загружаем приложения");
  expect(container.textContent).not.toContain("Первого приложения ещё нет");
  await act(async () => { reject(new Error("network offline")); });
  await settle(() => expect(container.querySelector('[role="alert"]')?.textContent).toContain("Не дозвонились до сервера"));
  expect(container.querySelector('[role="alert"]')?.textContent).toContain("Проекты никуда не делись");
  expect(container.textContent).not.toContain("Первого приложения ещё нет");
  await click("Проверить ещё раз");
  await settle(() => expect(container.textContent).toContain("Первого приложения ещё нет"));
  expect(container.textContent).not.toContain("Продолжите работу или запустите новую идею в MAX.");
  expect(link("Создать первое приложение")?.getAttribute("href")).toBe("/max/modules");
});

it("creates a native MAX project from a free brief on the demo without a module selection", async () => {
  mocks.list.mockResolvedValue([{ ...project, id: "modular", name: "Установленное решение", source: "modules" }]);
  const prompt = "Сделай поиск мероприятий с картой и списком участников";
  await render(true);
  await settle(() => expect(button("Создать первое приложение")).toBeDefined());
  expect(container.textContent).not.toContain("Установленное решение");
  expect(container.querySelector('a[href*="/max/modules"]')).toBeNull();
  await click("Создать приложение");
  expect(document.activeElement?.textContent).toBe("Что создаём?");
  await change("#max-project-name", "События рядом");
  await change("#max-project-idea", prompt);
  await click("Далее");
  await click("Далее");
  expect(document.querySelectorAll('.max-project-wizard input[type="checkbox"]:checked')).toHaveLength(0);
  await click("Далее");
  expect(mocks.create).not.toHaveBeenCalled();
  await click("Создать проект");
  await settle(() => expect(mocks.push).toHaveBeenCalledWith("/max/coffee?starter=1"));
  expect(mocks.create).toHaveBeenCalledExactlyOnceWith(expect.objectContaining({
    name: "События рядом",
    template: "max_miniapp",
    max_config: expect.objectContaining({ app_type: "custom", content: [], features: [] }),
    staff_settings: expect.objectContaining({ leads_enabled: false, orders_mode: null }),
  }));
  expect(sessionStorage.getItem("omnia:max:starter:coffee")).toContain(prompt);
});

it("keeps unsaved demo answers when the owner closes and reopens the wizard", async () => {
  await render(true);
  await click("Создать приложение");
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("Storage full"); });
  await change("#max-project-name", "Дневник");
  await change("#max-project-idea", "Дневник наблюдений за птицами");
  await click("Закрыть");
  await click("Создать приложение");
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value)
    .toBe("Дневник наблюдений за птицами");
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Не удалось сохранить черновик");
});

it("lets the demo owner choose between a saved draft and a new landing brief, including after reload", async () => {
  const owner = "owner@example.ru";
  const saved = { ...emptyMaxProjectDraft(), name: "Старый проект", idea: "Записи по существующему проекту" };
  const brief = "Создать дневник наблюдений с главной страницы";
  expect(startMaxProjectDraft(owner, saved)).toBe(true);
  expect(saveLandingPrompt(brief)).toBe(true);
  await render(true);
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expect(container.textContent).toContain("Сохранены черновик и новый бриф");
  expect(localStorage.getItem("yleum:landing-prompt")).toBeNull();

  await click("Открыть черновик «Старый проект»");
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(saved.idea);
  await click("Закрыть");
  await act(async () => root.render(null));
  await render(true);

  await click("Открыть черновик «Новый бриф с главной»");
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(brief);
  await change("#max-project-name", "Дневник");
  await click("Далее"); await click("Далее"); await click("Далее");
  await click("Создать проект");
  await settle(() => expect(mocks.push).toHaveBeenCalledWith("/max/coffee?starter=1"));
  expect(readMaxProjectDraft(owner)).toMatchObject(saved);
  expect(readMaxProjectDraft({ email: owner, source: "landing" })).toBeNull();
  expect(sessionStorage.getItem("omnia:max:starter:coffee")).toContain(brief);
});

it("resumes a demo wizard with the exact free text from the public entry", async () => {
  const prompt = "Дневник наблюдений с заметками по дням";
  expect(saveLandingPrompt(prompt)).toBe(true);
  await render(true);
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(prompt);
  expect(localStorage.getItem("yleum:landing-prompt")).toBeNull();
  await act(async () => root.render(null));
  await render(true);
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe(prompt);
  expect(mocks.create).not.toHaveBeenCalled();
});

it("validates the name, retains optional details through Back, and creates only after review", async () => {
  await openWizard();
  const dialog = document.querySelector('[role="dialog"]')!;
  const describedText = () => document.getElementById(dialog.getAttribute("aria-describedby") ?? "")?.textContent;
  expect(dialog.hasAttribute("aria-describedby")).toBe(false);
  expect(dialog.textContent).not.toContain("Название и идея станут основой первой сборки");
  expect(dialog.querySelector("#max-project-name-hint")?.textContent).toBe("От 2 до 100 символов");
  expect(dialog.querySelector("#max-project-name")?.getAttribute("aria-describedby")).toBe("max-project-name-hint");
  expect(dialog.querySelector("fieldset > legend")?.textContent).toBe("Что пользователь сможет делать?");
  const idea = dialog.querySelector<HTMLTextAreaElement>("#max-project-idea")!;
  expect(idea).not.toBeNull();
  expect(idea.required).toBe(true);
  expect(dialog.querySelector("#max-project-idea")?.getAttribute("placeholder")).toBe("Например, получать баллы, выбирать награды и оформлять заказ к выдаче");
  expect(dialog.querySelector("#max-project-idea")?.getAttribute("aria-describedby")).toBe("max-project-idea-limit");
  expect(button("Далее")?.disabled).toBe(true);
  await change("#max-project-name", "Кофе рядом");
  await change("#max-project-idea", "мало");
  expect(button("Далее").disabled).toBe(true);
  await change("#max-project-idea", "Получать баллы и выбирать награды");
  await click("Далее");
  expect(document.activeElement?.textContent).toBe("Для кого приложение?");
  expect(describedText()).toBe("Можно оставить эти поля пустыми и уточнить их позже.");
  await change("#max-audience", "Гости кофейни");
  await change("#max-action", "Выбрать награду");
  await click("Назад");
  expect(dialog.hasAttribute("aria-describedby")).toBe(false);
  expect(document.querySelector<HTMLInputElement>("#max-project-name")?.value).toBe("Кофе рядом");
  expect(document.querySelector<HTMLTextAreaElement>("#max-project-idea")?.value).toBe("Получать баллы и выбирать награды");
  await click("Далее");
  expect(document.querySelector<HTMLInputElement>("#max-audience")?.value).toBe("Гости кофейни");
  await click("Далее");
  const featuresStep = document.querySelector('[role="dialog"]')!.textContent;
  expect(featuresStep).toContain("Функции и оформление");
  expect(featuresStep).not.toContain("Самовывоз и оплата");
  expect(featuresStep).not.toContain("Время приготовления");
  await change("#max-brand", "молочный");
  await click("Далее");
  expect(document.activeElement?.textContent).toBe("Проверьте описание");
  expect(describedText()).toBe("После подтверждения создадим проект и откроем редактор для первой сборки.");
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Выбрать награду");
  expect(mocks.create).not.toHaveBeenCalled();
  await click("Создать проект");
  await settle(() => expect(mocks.push).toHaveBeenCalledWith("/max/coffee?starter=1"));
  expect(mocks.create).toHaveBeenCalledTimes(1);
  expect(mocks.create).toHaveBeenCalledWith({name:"Кофе рядом",template:"max_miniapp",
    management_module_opt_outs:[],
    staff_settings:{leads_enabled:false,orders_mode:null,prep_minutes:7},max_config:{
    app_name:"Кофе рядом",summary:"Мини-приложение для пользователей MAX",app_type:"custom",audience:"Гости кофейни",primary_action:"Выбрать награду",
    features:[],style:"brand",brand_colors:"молочный",management_modules:["catalog","orders","leads","bookings"],content:[],
    operator:{legal_name:""},support:{email:null,response_time:"Ответим в течение 2 рабочих дней"},
    legal:{age_rating:"0+",has_sales:false,has_user_content:false,marketing_notifications:false,personal_data_consent:true,terms_accepted:false,policy_url:""},max_url_attached:false,
  }});
  expect(mocks.save).not.toHaveBeenCalled();
  expect(sessionStorage.getItem("omnia:max:starter:coffee")).toContain("Получать баллы и выбирать награды");
});

it("keeps optional answers optional and locks duplicate submit and dismissal while creating", async () => {
  mocks.create.mockReturnValue(new Promise(() => {}));
  await openWizard();
  await chooseScenario("Лояльность");
  await change("#max-project-name", "Кофе рядом");
  expect(document.querySelector("#max-project-idea")).not.toBeNull();
  expect(button("Далее").disabled).toBe(false);
  await click("Далее"); await click("Далее"); await click("Далее");
  const review = document.querySelector('[aria-label="Сводка проекта"]');
  expect(review?.querySelector(".max-project-review__facts")?.textContent).toContain("Лояльность");
  expect(review?.textContent).not.toContain("Что оно делает");
  await act(async () => { button("Создать проект").click(); button("Создать проект").click(); });
  await settle(() => expect(mocks.create).toHaveBeenCalledTimes(1));
  expect(button("Создать проект").disabled).toBe(true);
  expect(button("Назад").disabled).toBe(true);
  await click("Закрыть");
  await act(async () => { document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })); });
  expect(document.querySelector('[role="dialog"]')).toBeTruthy();
});

async function chooseCatalogModule() {
  const label = [...document.querySelectorAll("label")].find(item => item.querySelector("span span")?.textContent === "Каталог")!;
  await act(async () => label.querySelector<HTMLInputElement>('input[type="checkbox"]')!.click());
}

it("reviews prompt products, preserves manual edits through Back and creates the canonical catalog in one request", async () => {
  await openWizard();
  await change("#max-project-name", "Кофейня");
  await chooseScenario("Каталог");
  await change("#max-project-idea", "Создай кофейню в стиле брутализм, латте 300 ₽, капучино 200 ₽");
  await click("Далее"); await click("Далее"); await chooseCatalogModule(); await click("Далее");
  const titles = () => [...document.querySelectorAll<HTMLInputElement>('input[id$="-title"]')];
  expect(titles().map(input => input.value)).toEqual(["латте", "капучино"]);
  await change('input[id$="-price"]', "350 ₽");
  await act(async () => document.querySelector<HTMLButtonElement>('[aria-label="Убрать позицию 2"]')!.click());
  await click("Назад"); await click("Назад"); await click("Назад");
  await change("#max-project-idea", "Создай кофейню, латте 300 ₽, капучино 200 ₽, американо 180 ₽");
  await click("Далее"); await click("Далее"); await click("Далее");
  expect(titles().map(input => input.value)).toEqual(["латте"]);
  expect(document.querySelector<HTMLInputElement>('input[id$="-price"]')!.value).toBe("350 ₽");
  expect(document.querySelector('[role="dialog"]')!.textContent).toContain("Описание изменилось");
  expect(mocks.create).not.toHaveBeenCalled();
  await click("Создать проект");
  await settle(() => expect(mocks.create).toHaveBeenCalledTimes(1));
  const content = mocks.create.mock.calls[0][0].max_config.content;
  expect(content).toHaveLength(1);
  expect(content[0]).toMatchObject({ title: "латте", price: "350 ₽", active: true, availability: "in_stock" });
  expect(content[0].id).toMatch(/^item-/);
  expect(mocks.save).not.toHaveBeenCalled();
  expect(sessionStorage.getItem("omnia:max:starter:coffee")).toContain("Начальный каталог: число сохранённых позиций в Yleum — 1.");
});

it("honors the owner's explicit empty catalog even when the brief contains priced products", async () => {
  await openWizard();
  await change("#max-project-name", "Кофейня");
  await chooseScenario("Каталог");
  await change("#max-project-idea", "Создай кофейню, латте 300 ₽, капучино 200 ₽");
  await click("Далее"); await click("Далее"); await chooseCatalogModule(); await click("Далее");
  await click("Начать с пустого каталога");
  expect(document.querySelectorAll('input[id$="-title"]')).toHaveLength(0);
  await click("Назад"); await click("Далее");
  expect(document.querySelectorAll('input[id$="-title"]')).toHaveLength(0);
  await click("Создать проект");
  await settle(() => expect(mocks.create).toHaveBeenCalledTimes(1));
  expect(mocks.create.mock.calls[0][0].max_config.content).toEqual([]);
  expect(sessionStorage.getItem("omnia:max:starter:coffee")).toContain("Начальный каталог: владелец подтвердил пустой каталог.");
});

it("retains the reviewed empty-catalog decision after securely connecting a provider credential", async () => {
  mocks.integrations.mockResolvedValue({ providers: [{
    key: "aitunnel", name: "AITUNNEL", category: "ai", description: "ИИ", capabilities: [],
    fields: [{ key: "api_key", label: "API-ключ", placeholder: "", help: "", secret: true, required: true }],
    available: true, recommended: false, requirement: null, docs_url: "https://docs.aitunnel.ru/",
    oauth_supported: false, oauth_available: false, connection_mode: "credentials",
  }] });
  mocks.connect.mockResolvedValue({});
  const token = "sk-" + "e".repeat(24);
  await openWizard();
  await change("#max-project-name", "Кофейня");
  await chooseScenario("Каталог");
  await change("#max-project-idea", `Кофейня, латте 300 ₽, капучино 200 ₽\nAITUNNEL token: "${token}"`);
  await click("Далее"); await click("Далее"); await chooseCatalogModule(); await click("Далее");
  await click("Начать с пустого каталога");
  await click("Создать проект");
  await settle(() => expect(mocks.push).toHaveBeenCalledWith("/max/coffee?starter=1"));
  expect(mocks.connect).toHaveBeenCalledTimes(1);
  expect(mocks.create.mock.calls[0][0].max_config.content).toEqual([]);
  expect(JSON.stringify(mocks.create.mock.calls[0][0])).not.toContain(token);
  const prompt = sessionStorage.getItem("omnia:max:starter:coffee")!;
  expect(prompt).toContain("Начальный каталог: владелец подтвердил пустой каталог.");
  expect(prompt).toContain("Интеграция AITUNNEL уже проверена");
  expect(prompt).not.toContain(token);
});

it("blocks an unnamed position and an overflowing proposal until the owner explicitly resolves it", async () => {
  await openWizard();
  await change("#max-project-name", "Каталог");
  await chooseScenario("Каталог");
  await change("#max-project-idea", Array.from({ length: 101 }, (_, index) => `Товар ${index + 1}: 300 ₽`).join("; "));
  await click("Далее"); await click("Далее"); await chooseCatalogModule(); await click("Далее");
  expect(button("Создать проект").disabled).toBe(true);
  await change('input[id$="-price"]', "350 ₽");
  expect(button("Создать проект").disabled).toBe(true);
  await click("Начать с пустого каталога");
  await click("Добавить позицию");
  expect(button("Создать проект").disabled).toBe(true);
  await change('input[id$="-title"]', "Матча");
  expect(button("Создать проект").disabled).toBe(false);
  expect(mocks.create).not.toHaveBeenCalled();
});

it("retains the review after a failed create so the same answers can be retried", async () => {
  mocks.create.mockRejectedValueOnce(new Error("offline")).mockResolvedValueOnce(project);
  await openWizard();
  await change("#max-project-name", "Кофе рядом");
  await change("#max-project-idea", "Получать баллы и выбирать награды");
  await click("Далее"); await click("Далее"); await click("Далее");
  await click("Создать проект");
  await settle(() => expect(button("Создать проект").disabled).toBe(false));
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Получать баллы и выбирать награды");
  await click("Создать проект");
  await settle(() => expect(mocks.push).toHaveBeenCalledWith("/max/coffee?starter=1"));
  expect(mocks.create).toHaveBeenCalledTimes(2);
});

it("uses readiness for the next project action and falls back to management when status fails", async () => {
  mocks.list.mockResolvedValue([project]);
  mocks.readiness.mockRejectedValueOnce(new Error("status unavailable"));
  await render();
  // Потеря связи описывается владельцу тем же правилом, что и остальные
  // ошибки: что случилось, опасно ли это и что делать дальше.
  await settle(() => expect(container.textContent).toContain("Не дозвонились до сервера"));
  expect(container.textContent).toContain("Приложение и данные это не ломает");
  expect(container.querySelector('.max-project-next')?.getAttribute("href")).toBe("/max/coffee/dashboard");
  mocks.readiness.mockResolvedValue({ items: [{ id: "build", done: true }] });
  await act(async () => { await client.invalidateQueries({ queryKey: ["max-readiness", "coffee"] }); });
  await settle(() => expect(container.querySelector('.max-project-next')?.textContent).toContain("Проверить документы"));
  expect(container.querySelector('.max-project-next')?.getAttribute("href")).toBe("/max/coffee/settings?tab=app&section=policies");
});

it("links each ready solution to its modular preset alongside saved drafts", async () => {
  const id = "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea";
  saveModuleDraft(moduleDraftKey("owner@example.ru", id), { ...emptyModuleDraft, name: "Студия Линия", stage: "appearance" });
  await render();
  await settle(() => expect(container.querySelector("#max-ideas-heading")?.textContent).toBe("Готовые решения"));
  expect([...container.querySelectorAll<HTMLAnchorElement>("a.max-studio-idea")].map(link => link.getAttribute("href"))).toEqual([
    "/max/modules?preset=retail", "/max/modules?preset=beauty", "/max/modules?preset=cafe",
  ]);
  const draft = container.querySelector("[data-project-draft]");
  expect(draft?.textContent).toContain("Студия Линия");
  expect(draft?.querySelector('[role="progressbar"]')?.getAttribute("aria-valuenow")).toBe("3");
  expect(draft?.querySelector("a")?.getAttribute("href")).toBe(`/max/modules?draft=${id}`);
  expect(document.querySelector('[role="dialog"]')).toBeNull();
  expectNoCreation();
});

it("deletes only the confirmed local draft and prevents its open composer from restoring it", async () => {
  const id = "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea";
  const own = moduleDraftKey("owner@example.ru", id);
  const other = moduleDraftKey("owner@example.ru", "b3ebd74b-3b4e-4e51-9ad0-b68d51122334");
  const foreign = moduleDraftKey("other@example.ru", id);
  const unnamed = { ...emptyModuleDraft, stage: "appearance" as const };
  const snapshot = saveModuleDraft(own, unnamed);
  saveModuleDraft(other, unnamed);
  saveModuleDraft(foreign, unnamed);
  expect(startMaxProjectDraft("owner@example.ru", { ...emptyMaxProjectDraft(), name: "Другой мастер" })).toBe(true);
  mocks.list.mockResolvedValue([project]);
  await render();
  const removeOwn = "Удалить черновик «Без названия (40901dea)»";
  expect(button("Удалить черновик «Без названия (51122334)»")).toBeTruthy();
  expect(button("Удалить черновик «Другой мастер»")).toBeUndefined();
  await change('input[aria-label="Найти проект"]', "40901DEA");
  expect(button(removeOwn)).toBeTruthy();
  expect(button("Удалить черновик «Без названия (51122334)»")).toBeUndefined();
  await change('input[aria-label="Найти проект"]', "");
  await click(removeOwn);
  const dialog = document.querySelector('[role="dialog"]');
  expect(dialog?.textContent).toContain("Черновик «Без названия (40901dea)», шаг 4 из 5");
  await click("Отмена");
  expect(localStorage.getItem(own)).toBe(snapshot);

  await click(removeOwn);
  await click("Удалить черновик");
  expect(button(removeOwn)).toBeUndefined();
  expect(button("Удалить черновик «Без названия (51122334)»")).toBeTruthy();
  expect(isCompletedModuleDraft(localStorage.getItem(own))).toBe(true);
  expect(saveModuleDraft(own, { ...unnamed, name: "Старая вкладка" })).toBeNull();
  expect(localStorage.getItem(other)).toBe(snapshot);
  expect(localStorage.getItem(foreign)).toBe(snapshot);
  expect(container.textContent).toContain("Другой мастер");
  expect(container.textContent).toContain(project.name);
  expect(mocks.remove).not.toHaveBeenCalled();
});

it("keeps a draft changed by another tab after the confirmation was opened", async () => {
  const key = moduleDraftKey("owner@example.ru", "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea");
  const draft = { ...emptyModuleDraft, name: "Салон" };
  saveModuleDraft(key, draft);
  await render();
  await click("Удалить черновик «Салон»");
  let updated: string | null = null;
  await act(async () => { updated = saveModuleDraft(key, { ...draft, description: "Описание из другой вкладки" }); });
  await click("Удалить черновик");
  expect(document.querySelector('[role="dialog"] [role="alert"]')?.textContent).toContain("Черновик изменился");
  expect(button("Удалить черновик").disabled).toBe(true);
  expect(localStorage.getItem(key)).toBe(updated);
  await click("Отмена");
  expect(button("Удалить черновик «Салон»")).toBeTruthy();
});

it("preserves a save that reaches storage before the overlapping deletion checks the snapshot", () => {
  const owner = "owner@example.ru";
  const id = "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea";
  const key = moduleDraftKey(owner, id);
  const initial = saveModuleDraft(key, emptyModuleDraft)!;
  const write = Storage.prototype.setItem;
  let intervened = false;
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, target, value) {
    write.call(this, target, value);
    if (!intervened && target !== key) {
      intervened = true;
      saveModuleDraft(key, { ...emptyModuleDraft, name: "Сохранено перед удалением" });
    }
  });

  expect(deleteModuleDraft(owner, id, initial)).toBe("changed");
  expect(intervened).toBe(true);
  expect(readModuleStorage(key)).toContain("Сохранено перед удалением");
  expect(saveModuleDraft(key, { ...emptyModuleDraft, name: "Последняя правка перед закрытием" }))
    .toBe(readModuleStorage(key));
  expect(readModuleStorage(key)).toContain("Последняя правка перед закрытием");
});

it("can remove the selected draft even when there is no space to reserve a new key", () => {
  const owner = "owner@example.ru";
  const id = "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea";
  const key = moduleDraftKey(owner, id);
  const initial = saveModuleDraft(key, { ...emptyModuleDraft, name: "Салон" })!;
  const write = Storage.prototype.setItem;
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, target, value) {
    if (!this.getItem(target)) throw new DOMException("Full", "QuotaExceededError");
    write.call(this, target, value);
  });
  expect(deleteModuleDraft(owner, id, initial)).toBe("deleted");
  expect(isCompletedModuleDraft(readModuleStorage(key))).toBe(true);
  expect(saveModuleDraft(key, emptyModuleDraft)).toBeNull();
});

it("does not bring back a deleted draft when an older save finishes after deletion", () => {
  const owner = "owner@example.ru";
  const id = "b3ebd74b-3b4e-4e51-9ad0-b68d40901dea";
  const key = moduleDraftKey(owner, id);
  const initial = saveModuleDraft(key, emptyModuleDraft)!;
  const write = Storage.prototype.setItem;
  let result: ReturnType<typeof deleteModuleDraft> | undefined;
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, target, value) {
    if (target === key && value.includes("Запоздалая правка")) result = deleteModuleDraft(owner, id, initial);
    write.call(this, target, value);
  });

  expect(saveModuleDraft(key, { ...emptyModuleDraft, name: "Запоздалая правка" })).toBeNull();
  expect(result).toBe("deleted");
  expect(isCompletedModuleDraft(readModuleStorage(key))).toBe(true);
  expect(isCompletedModuleDraft(localStorage.getItem(key))).toBe(true);
});
