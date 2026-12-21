import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api/client";
import { DESIGN_ALLOWANCE_CHANGED, designAllowanceQuery, type DesignAllowance } from "@/lib/api/design-allowance";
import { getModuleDesignProgress, moduleThemeQuery, suggestModuleTheme, type ModuleTheme } from "@/lib/api/max-module-projects";
import { MaxModuleAppearance } from "./MaxModuleSettings";
import { MaxDesignSuggestion, useDesignSuggestion } from "./MaxDesignSuggestion";

vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  getModuleDesignProgress: vi.fn().mockResolvedValue({ stage: null }),
  suggestModuleTheme: vi.fn(),
}));

const free: DesignAllowance = {
  plan_code: "free", limit: 1, remaining: 1, used: 0, reserved: 0, period: "lifetime", resets_at: null,
};
const paid: DesignAllowance = {
  plan_code: "pro", limit: 10, remaining: 8, used: 2, reserved: 0, period: "subscription", resets_at: "2027-01-15T10:00:00Z",
};
const brief = "Сделай кнопку синей";
const send = vi.fn<(text: string, requestId: string, ideas?: true) => Promise<string>>();
const result = vi.fn();
function Editor({ scope = "one", text = brief, ideasBrief }: { scope?: string; text?: string; ideasBrief?: string }) {
  const editor = useDesignSuggestion(scope, "demo", send, value => result(value), { confirmProgress: ideasBrief !== undefined });
  return <MaxDesignSuggestion editor={editor} busy={false} brief={text} ideasBrief={ideasBrief} label="Предложить интерфейс" />;
}

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
let close: (() => Promise<void>) | undefined;
async function render(element: React.ReactNode, client = new QueryClient()) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  close = async () => { await act(async () => root.unmount()); client.clear(); host.remove(); };
  await act(async () => root.render(<QueryClientProvider client={client}>{element}</QueryClientProvider>));
  const button = (text: string) => [...host.querySelectorAll("button")].find(b => b.textContent === text);
  async function click(text: string) {
    const b = button(text);
    expect(b?.disabled, text).toBe(false);
    await act(async () => b!.click());
  }
  async function see(text: string) {
    await vi.waitFor(() => expect(host.textContent).toContain(text));
  }
  return { host, button, click, see };
}
afterEach(async () => {
  await close?.(); close = undefined;
  sessionStorage.clear(); vi.restoreAllMocks(); vi.clearAllMocks(); send.mockReset();
});

it("refuses new AI requests while usage is unavailable, fetches the real balance on explicit retry", async () => {
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockRejectedValueOnce(new Error("network")).mockResolvedValue(paid);
  const ui = await render(<Editor />);
  await ui.see("Не удалось загрузить остаток");
  expect(ui.button("Предложить интерфейс")?.disabled).toBe(true);
  expect(ui.host.textContent).not.toContain("ИИ-правок доступно 0");
  await ui.click("Проверить остаток");
  await ui.see("ИИ-правок доступно 8 из 10");
  expect(ui.host.textContent).toContain("15 января");
  expect(quota).toHaveBeenCalledTimes(2);
  expect(send).not.toHaveBeenCalled();
});

it("allows successive new requests on an unlimited QA account", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({
    ...free, plan_code: "qa_internal", limit: 0, remaining: 0, used: 1, unlimited: true,
  });
  send.mockResolvedValue("предложение");
  const ui = await render(<Editor />);
  await ui.see("ИИ-правки без ограничений");
  await ui.click("Предложить интерфейс");
  await ui.click("Предложить другой вариант");
  expect(send).toHaveBeenCalledTimes(2);
  expect(send.mock.calls[0][1]).not.toBe(send.mock.calls[1][1]);
});

it("shows the reported design stage for the active request and clears it on delivery", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(paid);
  vi.mocked(getModuleDesignProgress).mockResolvedValueOnce({ stage: "retrying" });
  let deliver!: (value: string) => void;
  send.mockImplementation(() => new Promise(resolve => { deliver = resolve; }));
  const ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 8 из 10");
  await ui.click("Предложить интерфейс");
  await ui.see("Уточняем запрос. Модель готовит исправленный вариант…");
  expect(getModuleDesignProgress).toHaveBeenCalledWith("demo", send.mock.calls[0][1], expect.any(AbortSignal));
  await act(async () => deliver("предложение"));
  await ui.see("Предложить другой вариант");
  expect(ui.host.textContent).not.toContain("Модель готовит исправленный вариант");
});

it("replays the same request after a lost response and can reopen a delivered proposal after reload at zero", async () => {
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(free);
  send.mockRejectedValueOnce(new ApiError(0, { code: "internal_error", message: "lost response" })).mockResolvedValue("предложение");
  let ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 1 из 1");
  quota.mockResolvedValue({ ...free, reserved: 1, remaining: 0 });
  await ui.click("Предложить интерфейс");
  await ui.see("В обработке — 1");
  const id = send.mock.calls[0][1];
  await close!();
  ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 0 из 1");
  expect(send).toHaveBeenCalledTimes(1);
  quota.mockResolvedValue({ ...free, used: 1, remaining: 0 });
  await ui.click("Повторить запрос");
  await ui.see("Готовые варианты можно применять");
  expect(send.mock.calls[1]).toEqual([brief, id]);
  expect(ui.button("Предложить другой вариант")?.disabled).toBe(true);
  await close!();
  ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 0 из 1");
  await ui.click("Открыть последнее предложение");
  expect(send.mock.calls[2]).toEqual([brief, id]);
  expect(result).toHaveBeenCalledTimes(2);
  await close!();
  ui = await render(<Editor scope="other-project" />);
  await ui.see("ИИ-правок доступно 0 из 1");
  expect(ui.button("Открыть последнее предложение")).toBeUndefined();
  expect(ui.button("Предложить интерфейс")?.disabled).toBe(true);
});

it("reopens a saved proposal at zero allowance after a failed status request, without another submission", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({ ...free, remaining: 0, used: 1 });
  vi.mocked(getModuleDesignProgress)
    .mockRejectedValueOnce(new Error("network"))
    .mockResolvedValueOnce({ stage: "ready", result_json: JSON.stringify("готовый дизайн") });
  const id = "55030b91-e186-4dc7-a86d-d536e27e026e";
  sessionStorage.setItem("yleum:design-request:one:pending", JSON.stringify({ id, brief, delivered: false }));
  const ui = await render(<Editor />);
  await ui.see("Готовые варианты можно применять");
  await vi.waitFor(() => expect(result).toHaveBeenCalledExactlyOnceWith("готовый дизайн"), { timeout: 3800 });
  expect(getModuleDesignProgress).toHaveBeenLastCalledWith("demo", id, expect.any(AbortSignal));
  expect(send).not.toHaveBeenCalled();
  expect(sessionStorage.getItem("yleum:design-request:one:pending")).toBeNull();
  await ui.see("Предложить другой вариант");
  expect(ui.button("Предложить другой вариант")?.disabled).toBe(true);
});

it("keeps the original request when a legacy server rate-limits its saved proposal", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({ ...free, remaining: 0, used: 1 });
  vi.mocked(getModuleDesignProgress).mockResolvedValueOnce({ stage: "ready" });
  const id = "55030b91-e186-4dc7-a86d-d536e27e026e";
  sessionStorage.setItem("yleum:design-request:one:pending", JSON.stringify({ id, brief, delivered: false }));
  send.mockRejectedValueOnce(new ApiError(429, { code: "rate_limited", message: "Подождите немного" }))
    .mockResolvedValueOnce("готовый дизайн");
  const ui = await render(<Editor />);
  await ui.see("Повторить запрос");
  await vi.waitFor(() => expect(ui.host.querySelector('[role="alert"]')).not.toBeNull());
  expect(JSON.parse(sessionStorage.getItem("yleum:design-request:one:pending")!).id).toBe(id);
  await ui.click("Повторить запрос");
  expect(send.mock.calls).toEqual([[brief, id], [brief, id]]);
  expect(result).toHaveBeenCalledExactlyOnceWith("готовый дизайн");
});

it("permits a different brief when the interrupted request has no reservation", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(free);
  const id = "55030b91-e186-4dc7-a86d-d536e27e026e";
  sessionStorage.setItem("yleum:design-request:one:pending", JSON.stringify({ id, brief, delivered: false }));
  send.mockResolvedValue("новый дизайн");
  const text = "Оформи главную как плакат";
  const ui = await render(<Editor text={text} />);
  await vi.waitFor(() => expect(ui.button("Предложить интерфейс")?.disabled).toBe(false));
  await ui.click("Предложить интерфейс");
  expect(send.mock.calls[0][0]).toBe(text);
  expect(send.mock.calls[0][1]).not.toBe(id);
});

it("keeps an uncertain ideas request locked and retries with the original ID, brief, and mode", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(free);
  const progress = vi.mocked(getModuleDesignProgress);
  progress.mockRejectedValueOnce(new Error("network"));
  const id = "55030b91-e186-4dc7-a86d-d536e27e026e";
  const pending = { id, brief, delivered: false, ideas: true };
  sessionStorage.setItem("yleum:design-request:one:pending", JSON.stringify(pending));
  send.mockResolvedValue("идеи");
  const ui = await render(<Editor ideasBrief={brief} />);
  await ui.see("Не удалось подтвердить состояние запроса.");
  expect(ui.button("Повторить запрос идей")?.disabled).toBe(true);
  expect(ui.button("Предложить интерфейс")?.disabled).toBe(true);
  expect(send).not.toHaveBeenCalled();
  progress.mockResolvedValueOnce({ stage: null });
  await ui.click("Проверить состояние запроса");
  await vi.waitFor(() => expect(ui.button("Повторить запрос идей")?.disabled).toBe(false));
  await ui.click("Повторить запрос идей");
  await vi.waitFor(() => expect(result).toHaveBeenCalledExactlyOnceWith("идеи"));
  expect(send.mock.calls).toEqual([[brief, id, true]]);
  expect(JSON.parse(sessionStorage.getItem("yleum:design-request:one")!)).toEqual({ ...pending, delivered: true });
});

it("starts a genuinely new variation with a fresh ID only after another explicit click", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(paid);
  send.mockResolvedValue("предложение");
  const ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 8 из 10");
  await ui.click("Предложить интерфейс");
  await ui.see("Предложить другой вариант");
  await ui.click("Предложить другой вариант");
  expect(send.mock.calls[1][1]).not.toBe(send.mock.calls[0][1]);
});

it("keeps the previous delivered proposal when another tab spends the last available edit", async () => {
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue(paid);
  send.mockResolvedValueOnce("предложение").mockRejectedValueOnce(new ApiError(409, {
    code: "design_allowance_exhausted", message: "ИИ-правки закончились",
  })).mockResolvedValueOnce("предложение");
  const ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 8 из 10");
  await ui.click("Предложить интерфейс");
  await ui.see("Предложить другой вариант");
  quota.mockResolvedValue({ ...paid, remaining: 0, used: 10 });
  await ui.click("Предложить другой вариант");
  await ui.see("ИИ-правок доступно 0 из 10");
  expect(ui.button("Предложить другой вариант")?.disabled).toBe(true);
  await ui.click("Открыть последнее предложение");
  expect(send.mock.calls[2]).toEqual(send.mock.calls[0]);
});

it("the theme editor blocks a new AI style at zero and keeps manual styling available", async () => {
  vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValue({ ...free, used: 1, remaining: 0 });
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const theme: ModuleTheme = { accent: "#27272a", surface: "#ffffff", radius: 8, font: "system" };
  client.setQueryData(moduleThemeQuery("cafe").queryKey, { theme, version: 1 });
  const ui = await render(<MaxModuleAppearance id="cafe" updateHref="/modules" renderPreview={() => null} />, client);
  await ui.see("ИИ-правок доступно 0 из 1");
  const textarea = ui.host.querySelector("textarea")!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value")!.set!.call(textarea, brief);
    textarea.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(textarea.parentElement?.getAttribute("data-value")).toBe(brief);
  expect(ui.button("Предложить стиль с ИИ")?.disabled).toBe(true);
  const radius = [...ui.host.querySelectorAll<HTMLInputElement>("input[type=radio]")].find(el => el.parentElement?.textContent === "12 px")!;
  await act(async () => radius.click());
  expect(ui.button("Сохранить оформление")?.disabled).toBe(false);
  expect(suggestModuleTheme).not.toHaveBeenCalled();
});

it("refreshes the shared meter without submitting or trusting another tab's numbers", async () => {
  const quota = vi.spyOn(designAllowanceQuery, "queryFn").mockResolvedValueOnce(paid)
    .mockResolvedValue({ ...paid, remaining: 7, used: 3 });
  const ui = await render(<Editor />);
  await ui.see("ИИ-правок доступно 8 из 10");
  const signal = (key: string, value: string | null) =>
    window.dispatchEvent(new StorageEvent("storage", { key, newValue: value }));
  await act(async () => { signal("unrelated", "42"); signal(DESIGN_ALLOWANCE_CHANGED, null); });
  expect(quota).toHaveBeenCalledTimes(1);
  await act(async () => { signal(DESIGN_ALLOWANCE_CHANGED, "999"); });
  await ui.see("ИИ-правок доступно 7 из 10");
  expect(send).not.toHaveBeenCalled();
  expect(quota).toHaveBeenCalledTimes(2);
  await close!();
  close = undefined;
  signal(DESIGN_ALLOWANCE_CHANGED, "123");
  expect(quota).toHaveBeenCalledTimes(2);
});
