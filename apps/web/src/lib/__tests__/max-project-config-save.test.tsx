import { act } from "react";
import Link from "next/link";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { MaxProjectSetupDialog } from "@/components/max/MaxProjectSetupDialog";
import { MaxProjectDataApplyDialog } from "@/components/max/MaxProjectDataApplyDialog";
import { ApiError } from "@/lib/api/client";
import type { MaxProjectConfig, MaxProjectContent } from "@/lib/api/types";

const mocks = vi.hoisted(() => ({ get: vi.fn(), content: vi.fn(), save: vi.fn(), privacy: vi.fn(), success: vi.fn(), error: vi.fn(), info: vi.fn(), send: vi.fn(), push: vi.fn(), profile: vi.fn() }));
vi.mock("@/lib/api/owner-profile", () => ({ getOwnerProfile: () => mocks.profile() ?? Promise.resolve({id:"owner",user_chat_messages_limit:null,user_chat_messages_remaining:null}) }));
vi.mock("@/lib/api/max-studio", () => ({
  getMaxProjectConfig: mocks.get, getMaxProjectContent: mocks.content, saveMaxProjectConfig: mocks.save,
  prepareMaxPrivacyDraft: mocks.privacy,
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: mocks.push }) }));
vi.mock("@/lib/api/messages", () => ({ sendPrompt: mocks.send }));
vi.mock("sonner", () => ({ toast: { success: mocks.success, error: mocks.error, info: mocks.info } }));

const record: MaxProjectConfig = {
  project_id: "qa", config_version: 1, synced_snapshot_id: "same-build",
  updated_at: null, application_mode: "runtime",
  config: {
    app_name: "QA", app_type: "custom", summary: "QA profile", audience: "",
    primary_action: "", features: [], style: "clean", brand_colors: "", content: [],
    operator: { legal_name: "QA owner" },
    support: { email: null, response_time: "One day" },
    legal: { age_rating: "0+", has_sales: false, has_user_content: false,
      marketing_notifications: false, personal_data_consent: true, terms_accepted: false, policy_url: "" },
    max_url_attached: false,
  },
};

function deliveryFor(version: number, publicState: MaxProjectContent["public"]["state"] = "not_published", confirmed: number | null = null): MaxProjectContent {
  const target = { desired_config_version: version, controller_config_version: null, confirmed_config_version: null, checked_at: null, reason: null };
  return {
    project_id: "qa", config_version: version, content: [], saved: { state: "saved", config_version: version },
    public: { ...target, state: publicState, confirmed_config_version: confirmed },
    preview: { ...target, state: "not_created" },
  };
}
beforeEach(() => { mocks.content.mockResolvedValue(deliveryFor(1)); });
afterEach(() => { vi.resetAllMocks(); sessionStorage.clear(); });

async function mountCanonical() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const render = async (projectId = "qa") => {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId={projectId} display="page" /></QueryClientProvider>));
    await act(async () => { await vi.waitFor(() => expect(container.querySelector("#max-config-name")).not.toBeNull()); });
  };
  const button = (label: string) => [...container.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent?.trim() === label);
  const click = async (label: string) => {
    await act(async () => { await vi.waitFor(() => expect(button(label)?.disabled, label).toBe(false)); });
    await act(async () => button(label)!.click());
  };
  const change = async (id: string, value: string) => {
    const field = container.querySelector<HTMLInputElement | HTMLTextAreaElement>(`#${id}`)!;
    const proto = field instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    await act(async () => {
      Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(field, value);
      field.dispatchEvent(new Event("input", { bubbles: true }));
    });
  };
  const expectText = async (value: string) => {
    await act(async () => { await vi.waitFor(() => expect(container.textContent).toContain(value)); });
  };
  await render();
  return { container, button, click, change, expectText, switchProject: render,
    reopen: async () => { await act(async () => root.render(null)); await render(); },
    cleanup: async () => { await act(async () => root.unmount()); client.clear(); container.remove(); },
  };
}

it("prepares a reviewable privacy draft and applies only the edited text when the owner asks", async () => {
  mocks.get.mockResolvedValue(record);
  const note = "Проверьте назначение поля из сохранённой версии.";
  mocks.privacy.mockResolvedValue({ text: "Черновик по сохранённой версии", review_note: note });
  mocks.save.mockImplementation(async (_project, config) => ({ ...record, config_version: 2, config }));
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.click("Подготовить политику");
    expect(mocks.privacy).toHaveBeenCalledExactlyOnceWith("qa");
    expect(page.container.querySelector<HTMLTextAreaElement>("#max-policy-text")?.value).toBe("Черновик по сохранённой версии");
    expect(page.container.querySelector('[role="note"]')?.textContent).toBe(note);
    await page.change("max-policy-text", "Проверено владельцем");
    await page.click("Основное");
    expect(page.button("Изменить экраны с ИИ")?.disabled).toBe(true);
    expect(mocks.save).not.toHaveBeenCalled();
    await page.click("Документы");
    expect(page.container.querySelector('[role="note"]')?.textContent).toBe(note);
    await page.click("Применить политику");
    expect(mocks.save).toHaveBeenCalledExactlyOnceWith("qa", {
      ...record.config, legal: { ...record.config.legal, policy_text: "Проверено владельцем" },
    }, 1);
    expect(page.container.textContent).not.toContain(note);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("discards the owner's draft note on cancel and supports older drafts containing only text", async () => {
  mocks.get.mockResolvedValue(record);
  mocks.privacy.mockResolvedValueOnce({ text: "Первый черновик", review_note: "Заметка для владельца" })
    .mockResolvedValueOnce({ text: "Черновик по старому API" });
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.click("Подготовить политику");
    await page.expectText("Заметка для владельца");
    await page.click("Отменить правки");
    expect(page.container.textContent).not.toContain("Заметка для владельца");
    await page.click("Подготовить политику");
    expect(page.container.querySelector<HTMLTextAreaElement>("#max-policy-text")?.value).toBe("Черновик по старому API");
    expect(page.container.querySelector('[role="note"]')).toBeNull();
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("drops the previous project's draft note when navigating between projects", async () => {
  mocks.get.mockImplementation(async projectId => ({ ...record, project_id: projectId }));
  mocks.privacy.mockResolvedValue({ text: "Черновик", review_note: "Только для первого проекта" });
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.click("Подготовить политику");
    await page.expectText("Только для первого проекта");
    await page.switchProject("other");
    await page.click("Документы");
    expect(page.container.querySelector('[role="note"]')).toBeNull();
    expect(page.container.querySelector("#max-policy-text")).toBeNull();
  } finally { await page.cleanup(); }
});

it("keeps a second project's draft when a save finishes for the first project", async () => {
  mocks.get.mockImplementation(async projectId => ({ ...record, project_id: projectId }));
  mocks.privacy.mockImplementation(async projectId => ({ text: `Политика ${projectId}`, review_note: `Заметка ${projectId}` }));
  let finishSave!: (saved: MaxProjectConfig) => void;
  mocks.save.mockImplementation(() => new Promise(resolve => { finishSave = resolve; }));
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.click("Подготовить политику");
    await page.click("Применить политику");
    const [firstProject, savedConfig] = mocks.save.mock.calls[0];
    expect(firstProject).toBe("qa");
    await page.switchProject("other");
    await page.click("Документы");
    await page.click("Подготовить политику");
    await page.expectText("Заметка other");
    await act(async () => finishSave({ ...record, config_version: 2, config: savedConfig }));
    expect(page.container.querySelector<HTMLTextAreaElement>("#max-policy-text")?.value).toBe("Политика other");
    expect(page.container.querySelector('[role="note"]')?.textContent).toBe("Заметка other");
    expect(page.button("Применить политику")?.disabled).toBe(false);
    expect(mocks.success).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("restores the standard policy only when the owner confirms the cleared text", async () => {
  const config = { ...record.config, legal: { ...record.config.legal, policy_text: "Текст владельца" } };
  mocks.get.mockResolvedValue({ ...record, config });
  mocks.save.mockResolvedValue({ ...record, config_version: 2 });
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.change("max-policy-text", "");
    expect(mocks.save).not.toHaveBeenCalled();
    await page.click("Вернуть стандартную политику");
    expect(mocks.save.mock.calls[0][1].legal.policy_text).toBe("");
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("keeps the external policy and approved text during unrelated edits", async () => {
  const legal = { ...record.config.legal, policy_url: "https://example.org/privacy", policy_text: "Встроенная политика" };
  const saved = { ...record, config: { ...record.config, legal } };
  mocks.get.mockResolvedValue(saved);
  mocks.save.mockResolvedValue({ ...saved, config_version: 2 });
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    expect(page.button("Подготовить новый черновик")).toBeUndefined();
    expect(page.container.querySelector("#max-policy-text")).toBeNull();
    await page.change("max-support-email", "owner@example.org");
    await page.click("Сохранить изменения");
    expect(mocks.save.mock.calls[0][1].legal).toEqual(legal);
    expect(mocks.privacy).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("keeps a failed draft read separate from saving or generating an app", async () => {
  mocks.get.mockResolvedValue(record);
  mocks.privacy.mockRejectedValue(new ApiError(409, { code: "project_empty", message: "Сборка ещё не готова" }));
  const page = await mountCanonical();
  try {
    await page.click("Документы");
    await page.click("Подготовить политику");
    await page.expectText("после первой успешной сборки");
    expect(mocks.save).not.toHaveBeenCalled();
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it.each(["brand", "clean", "bright"] as const)("preserves the saved legacy style during an unrelated edit: %s", async style => {
  const saved = { ...record, config: { ...record.config, style } };
  mocks.get.mockResolvedValue(saved);
  mocks.save.mockImplementation(async (_project: string, config: MaxProjectConfig["config"]) => ({
    ...saved, config_version: 2, config,
  }));
  const page = await mountCanonical();
  try {
    expect(page.container.querySelector("#max-config-style")).toBeNull();
    expect(page.container.querySelector('label[for="max-config-colors"]')?.textContent).toBe("Цвета бренда");
    await page.change("max-config-name", "Новое имя");
    await page.click("Сохранить изменения");
    await page.expectText("Версия 2");
    expect(mocks.save).toHaveBeenCalledExactlyOnceWith("qa", { ...saved.config, app_name: "Новое имя" }, 1);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("moves only the edited profile fields over a fresh version after an explicit conflict rebase", async () => {
  mocks.get.mockResolvedValue(record);
  mocks.save.mockRejectedValueOnce(new ApiError(409, { code: "conflict", message: "Старая версия", details: { reason: "config_version_conflict" } }));
  const page = await mountCanonical();
  try {
    await page.change("max-config-name", "Моё название");
    await page.click("Документы"); await page.change("max-support-email", "new@example.test");
    await page.click("Сохранить изменения"); await page.expectText("Черновик остался в форме");
    expect(mocks.save).toHaveBeenCalledWith("qa", {
      ...record.config, app_name: "Моё название", support: { ...record.config.support, email: "new@example.test" },
    }, 1);
    expect(page.container.querySelector<HTMLInputElement>("#max-support-email")?.value).toBe("new@example.test");
    const fresh = { ...record, config_version: 2, config: {
      ...record.config, app_name: "Имя из другого окна", summary: "Другое описание", audience: "Новая аудитория",
      support: { ...record.config.support, response_time: "Новый срок" },
    } };
    const merged = { ...fresh.config, app_name: "Моё название", support: { ...fresh.config.support, email: "new@example.test" } };
    mocks.get.mockResolvedValue(fresh);
    await page.click("Загрузить актуальные данные"); await page.expectText("Некоторые поля изменены");
    await page.click("Перенести мои правки");
    expect(mocks.save).toHaveBeenCalledTimes(1);
    mocks.save.mockResolvedValue({ ...fresh, config_version: 3, config: merged });
    await page.click("Сохранить изменения"); await page.expectText("Версия 3");
    expect(mocks.save).toHaveBeenLastCalledWith("qa", merged, 2);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("discards a canonical edit and clears a version conflict without sending another write", async () => {
  mocks.get.mockResolvedValue(record);
  mocks.save.mockRejectedValueOnce(new ApiError(409, { code: "conflict", message: "Старая версия", details: { reason: "config_version_conflict" } }));
  const page = await mountCanonical();
  try {
    await page.change("max-config-name", "Первый черновик");
    await page.click("Отменить правки");
    expect(page.container.querySelector<HTMLInputElement>("#max-config-name")?.value).toBe(record.config.app_name);
    expect(mocks.save).not.toHaveBeenCalled();
    await page.change("max-config-name", "Второй черновик");
    await page.click("Сохранить изменения"); await page.expectText("Черновик остался в форме");
    const fresh = { ...record, config_version: 2, config: { ...record.config, app_name: "Другая версия" } };
    mocks.get.mockResolvedValue(fresh);
    await page.click("Загрузить актуальные данные"); await page.expectText("Некоторые поля изменены");
    await page.click("Отменить правки");
    expect(page.container.querySelector<HTMLInputElement>("#max-config-name")?.value).toBe("Другая версия");
    expect(page.container.querySelector('[role="alert"]')).toBeNull();
    expect(mocks.save).toHaveBeenCalledOnce();
  } finally { await page.cleanup(); }
});

it("retries the saved canonical version and only trusts matching delivery confirmation", async () => {
  const version = 8;
  const saved = { ...record, config_version: version };
  mocks.get.mockResolvedValue(saved);
  mocks.content.mockResolvedValue(deliveryFor(version, "applied", version - 1));
  mocks.save.mockRejectedValueOnce(new TypeError("Соединение прервано")).mockResolvedValue(saved);
  const page = await mountCanonical();
  try {
    await page.expectText("Применение не подтверждено");
    expect(page.container.textContent).not.toContain("Применение подтверждено");
    expect(page.button("Сохранить изменения")).toBeUndefined();
    await page.click("Повторить применение");
    await page.expectText("Попробуйте ещё раз");
    await page.expectText("Версия 8");
    await page.reopen(); await page.expectText("Версия 8"); await page.expectText("Применение не подтверждено");
    mocks.content.mockResolvedValue(deliveryFor(version, "applied", version));
    await page.click("Повторить применение"); await page.expectText("Применение подтверждено");
    expect(mocks.save.mock.calls).toEqual([["qa", saved.config, version], ["qa", saved.config, version]]);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("reconciles a save that persisted before delivery failed and retries with the new version", async () => {
  mocks.get.mockResolvedValue(record);
  const saved = { ...record, config_version: 2, synced_snapshot_id: null, config: { ...record.config, app_name: "Изменённое имя" } };
  mocks.save.mockImplementationOnce(async () => {
    mocks.get.mockResolvedValue(saved);
    mocks.content.mockResolvedValue(deliveryFor(2, "pending"));
    throw new ApiError(503, { code: "orchestrator_unavailable", message: "Данные сохранены на сервере, но ещё не применены. Повторите сохранение — генерация не нужна." });
  });
  const page = await mountCanonical();
  try {
    await page.change("max-config-name", "  Изменённое имя  ");
    await page.click("Сохранить изменения"); await page.expectText("Версия 2");
    await page.expectText("Повторить применение");
    expect(page.container.querySelector<HTMLInputElement>("#max-config-name")?.value).toBe("Изменённое имя");
    mocks.save.mockResolvedValue(saved);
    await page.click("Повторить применение");
    expect(mocks.save.mock.calls).toEqual([["qa", saved.config, 1], ["qa", saved.config, 2]]);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await page.cleanup(); }
});

it("protects unsaved app data on workspace navigation and saves it in place without AI", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const saved = { ...record, config_version: 2, config: { ...record.config, app_name: "Новое название" } };
  mocks.get.mockResolvedValue(record);
  mocks.save.mockResolvedValue(saved);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <div className="max-project-workspace">
        <Link href="/max/qa">К чату</Link>
        <MaxProjectSetupDialog projectId="qa" display="page" />
      </div>
    </QueryClientProvider>));
    await act(async () => { await vi.waitFor(() => expect(container.querySelector("#max-config-name")).not.toBeNull()); });
    expect(container.querySelector('a[href="/max/qa/catalog"]')?.textContent).toContain("Открыть каталог");
    expect([...container.querySelectorAll('[role="tab"]')].map(tab => tab.textContent?.trim())).not.toContain("Контент");
    const name = container.querySelector<HTMLInputElement>("#max-config-name")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Новое название");
      name.dispatchEvent(new Event("input", { bubbles: true }));
    });
    const link = container.querySelector("a[href='/max/qa']")!;
    const clickLink = () => {
      let canceled = false;
      link.addEventListener("click", (event) => { canceled = event.defaultPrevented; event.preventDefault(); }, { once: true });
      link.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true }));
      return canceled;
    };
    expect(clickLink()).toBe(true);
    expect(confirm).toHaveBeenCalledOnce();
    expect(name.value).toBe("Новое название");
    const save = [...container.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent === "Сохранить изменения")!;
    await act(async () => save.click());
    await act(async () => { await vi.waitFor(() => expect(container.textContent).toContain("Все изменения сохранены")); });
    expect(mocks.save).toHaveBeenCalledWith("qa", saved.config, 1);
    expect(mocks.success.mock.calls[0][1].description).toContain("Подключённые экраны");
    expect(mocks.success.mock.calls[0][1].description).not.toContain("документы обновлены");
    expect(container.querySelector<HTMLInputElement>("#max-config-name")?.value).toBe("Новое название");
    expect(clickLink()).toBe(false);
    expect(confirm).toHaveBeenCalledOnce();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { confirm.mockRestore(); await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("captures the full-config baseline on first edit and keeps it after background refresh and conflict", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  mocks.save.mockRejectedValue(new ApiError(409, { code: "conflict", message: "Данные изменились" }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container); const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    await act(async () => {
      const name = document.querySelector<HTMLInputElement>("#max-config-name")!;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Мой черновик");
      name.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => { client.setQueryData(["max-config", "qa"], { ...record, config_version: 2, config: { ...record.config, app_name: "Другая вкладка" } }); });
    for (let attempt = 0; attempt < 2; attempt++) {
      await act(async () => [...document.querySelectorAll<HTMLButtonElement>("button")].find(button => button.textContent === "Сохранить изменения")!.click());
      await act(async () => { await vi.waitFor(() => expect(mocks.save).toHaveBeenCalledTimes(attempt + 1)); });
      expect(mocks.save.mock.calls[attempt]).toEqual(["qa", { ...record.config, app_name: "Мой черновик" }, 1]);
      expect(document.querySelector<HTMLInputElement>("#max-config-name")!.value).toBe("Мой черновик");
    }
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("allows an explicit new attempt after terminal failure and persists it before dispatch", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  mocks.send.mockResolvedValueOnce({ run_id: "failed", run_status: "failed", replayed: true })
    .mockRejectedValueOnce(new Error("Ответ потерян"))
    .mockResolvedValue({ run_id: "retry", run_status: "pending", replayed: true });
  const close = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const click = async (label: string) => act(async () => {
    [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent === label)!.click();
  });
  const render = () => <QueryClientProvider client={client}><MaxProjectDataApplyDialog config={record} onClose={close} /></QueryClientProvider>;
  try {
    await act(async () => root.render(render()));
    await click("Запустить доработку");
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Повторить доработку")); });
    expect(close).not.toHaveBeenCalled();
    await click("Повторить доработку");
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Ответ потерян")); });
    const key = mocks.send.mock.calls[1][4].idempotencyKey;
    expect(key).not.toBe(mocks.send.mock.calls[0][4].idempotencyKey);
    expect(sessionStorage.getItem("omnia:max-config-apply-qa-1")).toBe(key);
    await act(async () => root.render(null));
    await act(async () => root.render(render()));
    await click("Запустить доработку");
    await act(async () => { await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(1)); });
    expect(mocks.send.mock.calls[2][4].idempotencyKey).toBe(key);
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it.each(["stale", "stale-at-admission", "legacy-stale-at-admission", "lost-response"])("keeps failed application review open: %s", async (failure) => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(failure === "stale" ? { ...record, config_version: 2 } : record);
  const error = failure.endsWith("-at-admission")
    ? new ApiError(409, {
      code: "source_changed", message: "Устаревший текст сервера",
      details: failure === "stale-at-admission" ? { reason: "config_version_conflict" } : undefined,
    })
    : new Error("Ответ потерян");
  mocks.send.mockRejectedValueOnce(error)
    .mockResolvedValue({ run_id: "original", message_id: "a", replayed: true });
  const close = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 } } });
  const configKey = ["max-config", record.project_id];
  client.setQueryData(configKey, record);
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const launch = () => [...document.querySelectorAll<HTMLButtonElement>("button")]
    .find(b => b.textContent?.includes("Запустить доработку"))!;
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxProjectDataApplyDialog config={record} onClose={close} />
    </QueryClientProvider>));
    await act(async () => { launch().click(); launch().click(); });
    await act(async () => { await vi.waitFor(() => expect(document.querySelector('[role="alert"]')).not.toBeNull()); });
    expect(close).not.toHaveBeenCalled();
    expect(mocks.push).not.toHaveBeenCalled();
    if (failure !== "lost-response") {
      expect(mocks.send).toHaveBeenCalledTimes(failure === "stale" ? 0 : 1);
      if (failure === "stale") expect(sessionStorage.getItem("omnia:max-config-apply-qa-1")).toBeNull();
      expect(document.querySelector('[role="alert"]')?.textContent).toBe(
        "Открытую версию настроек нельзя применить. Заново откройте настройки приложения и повторите применение.",
      );
      if (failure.endsWith("-at-admission")) {
        mocks.get.mockResolvedValue({ ...record, config_version: 2 });
        const reopened = await client.fetchQuery({
          queryKey: configKey, queryFn: () => mocks.get(record.project_id), staleTime: 60_000,
        });
        expect(reopened.config_version).toBe(2);
        expect(mocks.send).toHaveBeenCalledOnce();
      }
    } else {
      expect(mocks.send).toHaveBeenCalledTimes(1);
      expect(mocks.send.mock.calls[0][1]).toContain("Сохрани сложившееся оформление экранов");
      expect(mocks.send.mock.calls[0][1]).toContain("поле style из старых настроек само по себе не означает просьбу изменить дизайн");
      await act(async () => launch().click());
      await act(async () => { await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(1)); });
      expect(mocks.send).toHaveBeenCalledTimes(2);
      expect(mocks.send.mock.calls[1][4].idempotencyKey).toBe(mocks.send.mock.calls[0][4].idempotencyKey);
    }
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("groups product and appearance fields and gives content controls visible associated labels", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    const appearance = document.querySelector("#max-config-colors")?.closest("fieldset");
    expect(document.querySelector('[role="tabpanel"]')?.textContent).toContain("Можно заполнить позже");
    expect(appearance?.querySelector("legend")?.textContent).toBe("Оформление");
    expect(document.querySelector("#max-config-style")).toBeNull();
    expect(appearance?.contains(document.querySelector("#max-config-name"))).toBe(false);
    await act(async () => document.querySelectorAll<HTMLButtonElement>('[role="tab"]')[1].click());
    await act(async () => [...document.querySelectorAll<HTMLButtonElement>('[role="tabpanel"] button')].find(b => b.textContent?.includes("Добавить"))!.click());
    const inputs = [...document.querySelectorAll<HTMLInputElement | HTMLTextAreaElement>('[role="tabpanel"] input, [role="tabpanel"] textarea')];
    // Фото выбирается скрытым input[type=file] через видимую кнопку: у него
    // aria-label, а не <label>. Остальные поля позиции подписаны видимо.
    const fileInputs = inputs.filter(input => input instanceof HTMLInputElement && input.type === "file");
    expect(fileInputs).toHaveLength(1);
    expect(fileInputs[0].getAttribute("aria-label")).toBeTruthy();
    const labelled = inputs.filter(input => !fileInputs.includes(input as HTMLInputElement));
    expect(labelled).toHaveLength(7);
    for (const input of labelled) {
      expect(input.labels?.length).toBeGreaterThan(0);
      expect(input.labels?.[0].textContent?.trim()).toBeTruthy();
    }
    const visibility = document.querySelector<HTMLButtonElement>('[role="switch"]')!;
    expect(visibility.getAttribute("aria-checked")).toBe("true");
    await act(async () => visibility.click());
    expect(visibility.getAttribute("aria-checked")).toBe("false");
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("keeps owner/support and policy choices distinguishable without changing consent defaults", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    const tabs = [...document.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    await act(async () => tabs[2].click());
    for (const id of ["max-legal-name", "max-policy-url", "max-support-email"]) {
      const field = document.getElementById(id)!;
      // Nothing on this tab is required: requisites are never asked for, the
      // owner name and support email only shape the app's own documents.
      expect(field.getAttribute("aria-describedby")).toBeNull();
      expect(field.hasAttribute("required")).toBe(false);
    }
    expect(document.querySelector("#max-inn")).toBeNull();
    expect(document.querySelector("#max-support-phone")).toBeNull();
    expect([...document.querySelectorAll('[data-testid="max-settings-footer"] button')].map(button => button.textContent)).not.toContain("Изменить экраны с ИИ");
    expect(document.querySelector("#max-legal-name")?.closest("fieldset")?.querySelector("legend")?.textContent).toBe("Владелец в документах");
    expect(document.querySelector("#max-support-email")?.closest("fieldset")?.querySelector("legend")?.textContent).toBe("Связь с поддержкой");
    await act(async () => tabs[3].click());
    const checkboxes = [...document.querySelectorAll<HTMLInputElement>('[role="tabpanel"] input[type="checkbox"]')];
    expect(checkboxes.map(input => input.checked)).toEqual([false, true]);
    expect(document.querySelectorAll('[role="tabpanel"] button[aria-pressed="false"]')).toHaveLength(3);
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("explains blocked saving on any tab instead of leaving an unexplained disabled action", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue({ ...record, config: { ...record.config, app_name: "", summary: "" } });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    await act(async () => document.querySelectorAll<HTMLButtonElement>('[role="tab"]')[3].click());
    const footer = document.querySelector('[data-testid="max-settings-footer"]')!;
    expect(footer.querySelector('[role="status"]')).not.toBeNull();
    expect(footer.querySelector('[role="status"]')?.textContent).toMatch(/название.*описание/);
    expect(footer.querySelector<HTMLButtonElement>('button')?.disabled).toBe(true);
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it("supports keyboard tab selection, retains edited fields and closes accessibly without saving", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    const tabs = [...document.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
    await act(async () => { tabs[0].focus(); tabs[0].dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })); });
    expect(tabs[1].getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(tabs[1]);
    expect(document.querySelector('[role="tabpanel"]')?.getAttribute("aria-labelledby")).toBe(tabs[1].id);
    await act(async () => tabs[2].click());
    await act(async () => {
      const input = document.querySelector<HTMLInputElement>("#max-legal-name")!;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Несохранённый владелец");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => tabs[0].click());
    await act(async () => tabs[2].click());
    expect(document.querySelector<HTMLInputElement>("#max-legal-name")!.value).toBe("Несохранённый владелец");
    const close = [...document.querySelectorAll<HTMLButtonElement>('[role="dialog"] button')].find(button => button.textContent === "Закрыть");
    expect(close).toBeDefined();
    await act(async () => close!.click());
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it.each([false, true])("saves/retries the owner tab and refreshes preview without a build (pending=%s)", async (pending) => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  mocks.get.mockResolvedValue(pending ? { ...record, synced_snapshot_id: null } : record);
  const updated = pending ? record : { ...record, config_version: 2,
    config: { ...record.config, operator: { ...record.config.operator, legal_name: "Updated QA owner" } } };
  mocks.save.mockImplementation(async () => {
    mocks.get.mockResolvedValue(updated);
    return updated;
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  const wait = async (read: () => void) => { await act(async () => { await vi.waitFor(read); }); };
  try {
    await act(async () => {
      root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>);
    });
    await act(async () => { container.querySelector<HTMLButtonElement>("button")!.click(); });
    await wait(() => expect(document.querySelector("#max-config-name")).not.toBeNull());
    await act(async () => {
      [...document.querySelectorAll<HTMLButtonElement>("[role=tab]")].find(b => b.textContent === "Документы")!.click();
    });
    expect((document.querySelector("#max-legal-name") as HTMLInputElement).value).toBe("QA owner");
    if (!pending) {
      await act(async () => {
        const input = document.querySelector("#max-legal-name") as HTMLInputElement;
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Updated QA owner");
        input.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    await act(async () => {
      [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.includes("Сохранить изменения"))!.click();
    });
    await wait(() => expect(mocks.success).toHaveBeenCalled());
    expect(mocks.save).toHaveBeenCalledWith("qa", updated.config, 1);
    expect(mocks.success.mock.calls[0][1].description).toContain("Доставка данных в предпросмотр подтверждена");
    expect(mocks.success.mock.calls[0][1].description).toContain("ИИ не запускался");
    expect(mocks.send).not.toHaveBeenCalled();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ["max-preview-session", "qa"] });
    await act(async () => { container.querySelector<HTMLButtonElement>("button")!.click(); });
    await wait(() => expect(document.querySelector("#max-config-name")).not.toBeNull());
    expect((document.querySelector("#max-config-name") as HTMLInputElement).value).toBe("QA");
  } finally {
    await act(async () => root.unmount());
    client.clear();
    container.remove();
  }
});

it.each(["я".repeat(19_992) + "КОНЕЦ ТЗ", "я".repeat(20_001)])("keeps the entire pasted description and validates before saving (%#.0)", async (brief) => {
  (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  mocks.get.mockResolvedValue(record);
  mocks.save.mockResolvedValue(record);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => { root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>); });
    await act(async () => { container.querySelector<HTMLButtonElement>("button")!.click(); });
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-summary")).not.toBeNull()); });
    const input = document.querySelector<HTMLTextAreaElement>("#max-config-summary")!;
    expect(input.maxLength).toBe(-1);
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(input, brief);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(input.value).toBe(brief);
    const save = [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.includes("Сохранить изменения"))!;
    expect(save.disabled).toBe(brief.length > 20_000);
    await act(async () => { save.click(); });
    if (brief.length > 20_000) expect(mocks.save).not.toHaveBeenCalled();
    else {
      await act(async () => { await vi.waitFor(() => expect(mocks.save).toHaveBeenCalled()); });
      expect(mocks.save.mock.calls[0][1].summary).toBe(brief);
    }
  } finally {
    await act(async () => { root.unmount(); });
    container.remove(); client.clear();
  }
});


it.each(["panel", "page"] as const)("saves the draft before offering the version-bound AI screen action in %s", async (display) => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  let finishSave!: (value: MaxProjectConfig) => void;
  mocks.save.mockImplementation(() => new Promise(resolve => { finishSave = resolve; }));
  mocks.send.mockResolvedValue({ run_id: "run", message_id: "a", mode: "edit", run_status: "pending" });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === label);
  const click = async (label: string) => { expect(button(label)).toBeDefined(); await act(async () => button(label)!.click()); };
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" display={display} /></QueryClientProvider>));
    if (display === "panel") await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    if (display === "panel") {
      await click("Контент");
      await click("Добавить позицию");
    } else {
      const name = container.querySelector<HTMLInputElement>("#max-config-name")!;
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(name, "Обновлённое приложение");
        name.dispatchEvent(new Event("input", { bubbles: true }));
      });
    }
    await click("Изменить экраны с ИИ");
    expect(mocks.send).not.toHaveBeenCalled();
    expect(mocks.push).not.toHaveBeenCalled();
    expect(button("Запустить доработку")).toBeUndefined();
    const updated = { ...record, config_version: 2, config: mocks.save.mock.calls[0][1] };
    if (display === "panel") expect(updated.config.content).toHaveLength(1);
    else expect(updated.config.app_name).toBe("Обновлённое приложение");
    const policies = document.querySelector<HTMLButtonElement>('[role="tab"][id$="-policies"]');
    if (display === "page") await act(async () => policies!.click());
    mocks.get.mockResolvedValue(updated);
    await act(async () => finishSave(updated));
    await act(async () => { await vi.waitFor(() => expect(button("Запустить доработку")).toBeDefined()); });
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("баланс");
    expect(mocks.send).not.toHaveBeenCalled();
    if (display === "page") {
      await click("Не запускать ИИ");
      await act(async () => { await vi.waitFor(() => expect(document.activeElement).toBe(policies)); });
      expect(mocks.send).not.toHaveBeenCalled();
      return;
    }
    await click("Запустить доработку");
    await act(async () => { await vi.waitFor(() => expect(mocks.send).toHaveBeenCalledTimes(1)); });
    expect(mocks.send.mock.calls[0][0]).toBe("qa");
    expect(mocks.send.mock.calls[0][4]).toMatchObject({ skipClarify: true, maxConfigVersion: 2, idempotencyKey: "max-config-apply-qa-2" });
    expect(mocks.push).toHaveBeenCalledWith("/max/qa");
  } finally {
    await act(async () => root.unmount()); container.remove(); client.clear();
  }
});

it("saves an ordinary new catalog item without offering or starting an AI refinement", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  mocks.save.mockImplementation(async (_project: string, config: MaxProjectConfig["config"]) => ({ ...record, config_version: 2, config }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(value => value.textContent?.trim() === label);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    await act(async () => button("Контент")!.click());
    await act(async () => button("Добавить позицию")!.click());
    const title = document.querySelector<HTMLInputElement>('[aria-label="Название элемента 1"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(title, "Мокко");
      title.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(button("Сохранить изменения")).toBeDefined();
    expect(button("Изменить экраны с ИИ")).toBeDefined();
    expect(button("Сохранить и применить")).toBeUndefined();
    await act(async () => button("Сохранить изменения")!.click());
    await act(async () => { await vi.waitFor(() => expect(mocks.success).toHaveBeenCalledOnce()); });
    expect(mocks.save).toHaveBeenCalledOnce();
    expect(mocks.save.mock.calls[0][1].content[0].title).toBe("Мокко");
    expect(mocks.send).not.toHaveBeenCalled();
    expect(mocks.push).not.toHaveBeenCalled();
    expect(button("Запустить доработку")).toBeUndefined();
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  } finally { await act(async () => root.unmount()); container.remove(); client.clear(); }
});

it("показывает снаружи, какая вкладка блокирует публикацию", async () => {
  // Четыре вкладки выглядели одинаково, хотя публикацию блокирует ровно одна:
  // владелец либо заполнял всё подряд, либо упирался в отказ при публикации.
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" /></QueryClientProvider>));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });

    const policies = [...document.querySelectorAll<HTMLButtonElement>('[role="tab"]')].at(-1)!;
    expect(policies.textContent).toContain("Политики");
    expect(policies.getAttribute("data-required")).toBe("pending");
    expect(policies.querySelector(".max-setup-tab-mark")?.getAttribute("aria-label")).toBe("Нужно для публикации");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Для публикации нужно одно");
    // На остальных вкладках метки нет: они не блокируют запуск.
    expect(document.querySelectorAll(".max-setup-tab-mark")).toHaveLength(1);

    // Как только документы подтверждены, метка становится галочкой.
    await act(async () => policies.click());
    const consent = [...document.querySelectorAll<HTMLInputElement>('[role="tabpanel"] input[type="checkbox"]')][0];
    await act(async () => consent.click());
    expect(policies.getAttribute("data-required")).toBe("done");
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("Всё, что нужно для публикации, заполнено");
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it.each([
  { code: "generation_draining", error: new ApiError(503, { code: "generation_draining", message: "Generation is draining for deployment" }), level: "info", title: "Сервис обновляется", description: "Подождите несколько минут и повторите сохранение. Введённые данные останутся в форме." },
  { code: "saved-delivery-unconfirmed", error: new ApiError(503, { code: "orchestrator_unavailable", message: "Данные сохранены на сервере, но ещё не применены. Повторите сохранение — генерация не нужна." }), level: "info", title: "Данные сохранены", description: "Данные сохранены на сервере, но ещё не применены. Повторите сохранение — генерация не нужна." },
  { code: "other-api", error: new ApiError(503, { code: "internal_error", message: "Другая ошибка сохранения" }), level: "error", title: "Не удалось сохранить", description: "Другая ошибка сохранения" },
  { code: "active-build", error: new ApiError(409, { code: "conflict", message: "Дождитесь завершения сборки" }), level: "info", title: "Сборка ещё выполняется", description: "Дождитесь завершения сборки" },
  { code: "network", error: new Error("Network failed"), level: "error", title: "Не удалось сохранить", description: "Попробуйте ещё раз" },
])("preserves the content draft without retrying a refused save: $code", async ({ error, level, title, description }) => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.get.mockResolvedValue(record);
  let rejectSave!: (error: Error) => void;
  mocks.save.mockImplementation(() => new Promise((_resolve, reject) => { rejectSave = reject; }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const changedOpen = vi.fn();
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const button = (label: string) => [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === label)!;
  const render = () => <QueryClientProvider client={client}><MaxProjectSetupDialog projectId="qa" onOpenChange={changedOpen} /></QueryClientProvider>;
  try {
    await act(async () => root.render(render()));
    await act(async () => container.querySelector<HTMLButtonElement>("button")!.click());
    await act(async () => { await vi.waitFor(() => expect(document.querySelector("#max-config-name")).not.toBeNull()); });
    await act(async () => button("Контент").click());
    await act(async () => button("Добавить позицию").click());
    const input = document.querySelector<HTMLInputElement>('[aria-label="Название элемента 1"]')!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "Несохранённая QA позиция");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => button("Сохранить изменения").click());
    expect(mocks.save).toHaveBeenCalledTimes(1);
    const submitted = JSON.stringify(mocks.save.mock.calls[0][1]);
    expect(mocks.save.mock.calls[0][1].content[0].title).toBe("Несохранённая QA позиция");
    await act(async () => rejectSave(error));
    const notification = level === "info" ? mocks.info : mocks.error;
    await act(async () => { await vi.waitFor(() => expect(notification).toHaveBeenCalledWith(title, expect.objectContaining({ description }))); });
    expect((level === "info" ? mocks.error : mocks.info)).not.toHaveBeenCalled();
    expect(mocks.success).not.toHaveBeenCalled();
    expect(document.querySelector('[role="dialog"]')).not.toBeNull();
    expect(document.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]')?.textContent).toContain("Контент");
    expect(input.value).toBe("Несохранённая QA позиция");
    expect(changedOpen).not.toHaveBeenCalledWith(false);
    await act(async () => { await vi.waitFor(() => expect(button("Сохранить изменения").disabled).toBe(false)); });
    await act(async () => { root.render(render()); await new Promise(resolve => setTimeout(resolve, 1100)); });
    expect(mocks.save).toHaveBeenCalledTimes(1);
    expect(JSON.stringify(mocks.save.mock.calls[0][1])).toBe(submitted);
    expect(mocks.send).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

it.each(["fresh-Free0","saved-Free0","paid"])("saved data refinement quota keeps configuration usable: %s",async(mode)=>{
 Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});
 const exhausted=mode!=="paid";mocks.profile.mockResolvedValue({id:"owner",user_chat_messages_limit:exhausted?1:null,user_chat_messages_remaining:exhausted?0:null});
 mocks.get.mockResolvedValue(record);mocks.send.mockResolvedValue({run_id:"existing",message_id:"m",replayed:true,run_status:"pending"});
 if(mode==="saved-Free0")sessionStorage.setItem("omnia:max-config-apply-qa-1","existing-saved-key");
 const close=vi.fn();const client=new QueryClient({defaultOptions:{queries:{retry:false,gcTime:0}}});const container=document.createElement("div");document.body.append(container);const root=createRoot(container);
 const button=(label:string)=>[...document.querySelectorAll<HTMLButtonElement>("button")].find(b=>b.textContent?.trim()===label)!;
 try {
  await act(async()=>root.render(<QueryClientProvider client={client}><MaxProjectDataApplyDialog config={record} onClose={close}/></QueryClientProvider>));
  await act(async()=>{await vi.waitFor(()=>expect(mocks.profile).toHaveBeenCalled());await new Promise(resolve=>setTimeout(resolve,0));});
  expect(button("Не запускать ИИ").disabled).toBe(false);
  const launch=button("Запустить доработку");expect(launch.disabled).toBe(mode==="fresh-Free0");
  if(mode==="fresh-Free0"){
   expect(document.body.textContent).toContain("Осталось сообщений: 0 из 1 на весь аккаунт");
   await act(async()=>launch.click());expect(mocks.send).not.toHaveBeenCalled();await act(async()=>button("Не запускать ИИ").click());expect(close).toHaveBeenCalledOnce();
  }else{
   await act(async()=>launch.click());await act(async()=>{await vi.waitFor(()=>expect(mocks.send).toHaveBeenCalledOnce());});
   if(mode==="saved-Free0")expect(mocks.send.mock.calls[0][4].idempotencyKey).toBe("existing-saved-key");
   else expect(document.body.textContent).not.toContain("Осталось сообщений");
  }
 }finally{await act(async()=>root.unmount());client.clear();container.remove();}
});
it("Free accepted saved-data attempt refreshes owner to0 and terminal new attempt is blocked",async()=>{
 Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true});let remaining=1;
 mocks.profile.mockImplementation(async()=>({id:"owner",user_chat_messages_limit:1,user_chat_messages_remaining:remaining}));mocks.get.mockResolvedValue(record);
 mocks.send.mockImplementation(async()=>{remaining=0;return{run_id:"terminal",message_id:"m",replayed:true,run_status:"failed"};});
 const client=new QueryClient({defaultOptions:{queries:{retry:false,gcTime:0}}});const container=document.createElement("div");document.body.append(container);const root=createRoot(container);
 const button=(label:string)=>[...document.querySelectorAll<HTMLButtonElement>("button")].find(b=>b.textContent?.trim()===label)!;
 try{
  await act(async()=>root.render(<QueryClientProvider client={client}><MaxProjectDataApplyDialog config={record} onClose={()=>{}}/></QueryClientProvider>));
  await act(async()=>{await vi.waitFor(()=>expect(document.body.textContent).toContain("Осталось сообщений: 1"));});
  await act(async()=>button("Запустить доработку").click());
  await act(async()=>{await vi.waitFor(()=>expect(document.body.textContent).toContain("Осталось сообщений: 0"));});
  expect(mocks.profile.mock.calls.length).toBeGreaterThan(1);expect(button("Повторить доработку").disabled).toBe(true);expect(mocks.send).toHaveBeenCalledOnce();
 }finally{await act(async()=>root.unmount());client.clear();container.remove();}
});


it.each(["pending", "error"])("persists first saved-data dispatch with %s profile and reopens its lost acceptance at Free0", async (profileState) => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.profile.mockImplementation(() => profileState === "pending"
    ? new Promise(() => {}) : Promise.reject(new Error("Профиль недоступен")));
  mocks.get.mockResolvedValue(record);
  const close = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const storageKey = "omnia:max-config-apply-qa-1";
  const button = () => [...document.querySelectorAll<HTMLButtonElement>("button")]
    .find(b => b.textContent?.trim() === "Запустить доработку")!;
  const render = () => <QueryClientProvider client={client}><MaxProjectDataApplyDialog config={record} onClose={close} /></QueryClientProvider>;
  let markerAtDispatch: string | null = null;
  mocks.send.mockImplementationOnce(async () => {
    markerAtDispatch = sessionStorage.getItem(storageKey);
    throw new Error("Ответ потерян после принятия");
  }).mockResolvedValue({ run_id: "accepted", message_id: "m", run_status: "pending", replayed: true });
  try {
    await act(async () => root.render(render()));
    await act(async () => { await vi.waitFor(() => expect(client.getQueryState(["owner-profile"])?.status).toBe(profileState)); });
    await act(async () => button().click());
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Ответ потерян после принятия")); });
    const key = mocks.send.mock.calls[0][4].idempotencyKey;
    expect(markerAtDispatch).toBe(key);
    expect(sessionStorage.getItem(storageKey)).toBe(key);
    expect(close).not.toHaveBeenCalled();
    await act(async () => root.render(null));
    client.removeQueries({ queryKey: ["owner-profile"] });
    mocks.profile.mockResolvedValue({ id: "owner", user_chat_messages_limit: 1, user_chat_messages_remaining: 0 });
    await act(async () => root.render(render()));
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Осталось сообщений: 0")); });
    expect(button().disabled).toBe(false);
    await act(async () => button().click());
    await act(async () => { await vi.waitFor(() => expect(close).toHaveBeenCalledOnce()); });
    expect(mocks.send).toHaveBeenCalledTimes(2);
    expect(mocks.send.mock.calls[1][4].idempotencyKey).toBe(key);
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});


it("clears the first dispatch marker after a definitive Free quota refusal", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  mocks.profile.mockResolvedValue({ id: "owner", user_chat_messages_limit: 1, user_chat_messages_remaining: 1 });
  mocks.get.mockResolvedValue(record);
  const storageKey = "omnia:max-config-apply-qa-1";
  let markerAtDispatch: string | null = null;
  mocks.send.mockImplementation(async () => {
    markerAtDispatch = sessionStorage.getItem(storageKey);
    mocks.profile.mockResolvedValue({ id: "owner", user_chat_messages_limit: 1, user_chat_messages_remaining: 0 });
    throw new ApiError(402, { code: "entitlement_exceeded", message: "Выберите тариф", details: { entitlement: "free_chat_messages" } });
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } });
  const container = document.createElement("div"); document.body.append(container);
  const root = createRoot(container);
  const close = vi.fn();
  const render = () => <QueryClientProvider client={client}><MaxProjectDataApplyDialog config={record} onClose={close} /></QueryClientProvider>;
  const launch = () => [...document.querySelectorAll<HTMLButtonElement>("button")].find(b => b.textContent?.trim() === "Запустить доработку")!;
  try {
    await act(async () => root.render(render()));
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Осталось сообщений: 1")); });
    await act(async () => launch().click());
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Осталось сообщений: 0")); });
    expect(markerAtDispatch).toBe("max-config-apply-qa-1");
    expect(sessionStorage.getItem(storageKey)).toBeNull();
    expect(launch().disabled).toBe(true);
    await act(async () => root.render(null));
    await act(async () => root.render(render()));
    await act(async () => { await vi.waitFor(() => expect(document.body.textContent).toContain("Осталось сообщений: 0")); });
    expect(launch().disabled).toBe(true);
    await act(async () => launch().click());
    expect(mocks.send).toHaveBeenCalledOnce();
    expect(close).not.toHaveBeenCalled();
  } finally { await act(async () => root.unmount()); client.clear(); container.remove(); }
});

async function mountModuleDocs() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const client = new QueryClient({defaultOptions: {queries: {retry:false}}});
  const host = document.createElement("div");
  const root = createRoot(host);
  await act(async () => root.render(<QueryClientProvider client={client}>
    <MaxProjectSetupDialog projectId="qa" display="module" initialSection="policies"/>
  </QueryClientProvider>));
  return {host, cleanup: async () => { await act(async () => root.unmount()); client.clear(); }};
}

it("reviews the draft documents without accepting or saving on open", async () => {
  mocks.get.mockResolvedValue(record);
  const {host, cleanup} = await mountModuleDocs();
  try {
    await vi.waitFor(() => expect(host.querySelectorAll("summary")).toHaveLength(2));
    const [confirm, personal] = host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]');
    for (const summary of host.querySelectorAll("summary")) await act(async () => summary.click());
    expect(host.querySelectorAll("details[open]")).toHaveLength(2);
    expect(host.textContent).toContain("QA owner");
    expect(host.textContent).toContain("QA profile");
    expect(host.textContent).not.toContain("Заказы и оплата");
    await act(async () => host.querySelector<HTMLButtonElement>("[aria-pressed]")!.click());
    expect(host.textContent).toContain("Заказы и оплата");
    expect(personal.checked).toBe(true);
    expect(confirm.checked).toBe(false);
    await act(async () => confirm.click());
    expect(host.querySelector('[data-required="done"]')).not.toBeNull();
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await cleanup(); }
});

it.each(["https://example.org/privacy", "", "javascript:alert(1)"])("respects policy source %s", async policy_url => {
  mocks.get.mockResolvedValue({...record,config:{...record.config,legal:{
    ...record.config.legal,policy_url,policy_text:"Полный текст владельца"}}});
  const {host,cleanup} = await mountModuleDocs();
  try {
    await vi.waitFor(() => expect(host.querySelector(".max-doc-review")).not.toBeNull());
    const link = host.querySelector(".max-doc-review a");
    expect(link?.getAttribute("href")).toBe(policy_url.startsWith("https:") ? policy_url : undefined);
    expect(host.textContent?.includes("Полный текст владельца")).toBe(!policy_url);
  } finally {await cleanup();}
});

it("keeps the retry available without presenting documents on a failed request", async () => {
  mocks.get.mockRejectedValue(new Error("offline"));
  const {host, cleanup} = await mountModuleDocs();
  try {
    await vi.waitFor(() => expect(host.querySelector("[role=alert]")).not.toBeNull());
    await act(async () => host.querySelector<HTMLButtonElement>("[role=alert] button")!.click());
    expect(mocks.get).toHaveBeenCalledTimes(2);
    expect(host.querySelector("details,input")).toBeNull();
    expect(mocks.save).not.toHaveBeenCalled();
  } finally { await cleanup(); }
});
