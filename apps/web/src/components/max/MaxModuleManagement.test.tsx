import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, expect, it, vi } from "vitest";
import { loginLiveDesktop, confirmLiveAdmin, getLiveAdmins, getLiveManagement, revokeLiveAdmin, type LiveManagement } from "@/lib/api/max-module-projects";
import { ApiError } from "@/lib/api/client";
import { MaxModuleManagement } from "./MaxModuleManagement";

vi.mock("@/lib/api/max-module-projects", () => ({
  loginLiveDesktop: vi.fn(), getLiveManagement: vi.fn(), confirmLiveAdmin: vi.fn(), getLiveAdmins: vi.fn(), revokeLiveAdmin: vi.fn(),
}));
const live: LiveManagement = { state: "ready", publication_id: "release-a", admin_count: 0,
  max_url: "https://max.ru/example?startapp", public_url: "https://example.test" };
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
let root: ReturnType<typeof createRoot> | undefined;
async function setup() {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const host = document.createElement("div");
  root = createRoot(host);
  await act(async () => root!.render(<QueryClientProvider client={client}>
    <MaxModuleManagement id="project" refunds><span>draft-only</span></MaxModuleManagement>
  </QueryClientProvider>));
  return host;
}
async function until(assertion: () => void) {
  await vi.waitFor(async () => { await act(async () => {}); assertion(); });
}
afterEach(async () => {
  await act(async () => root?.unmount());
  client.clear();
  vi.resetAllMocks();
});

it.each(["requires_update", "unavailable", "network-error"] as const)("never opens a cached draft when %s", async state => {
  client.setQueryData(["max-module-live-management", "project"], { ...live, state: "not_published" });
  let settle!: () => void;
  vi.mocked(getLiveManagement).mockImplementation(() => new Promise((ok, no) => {
    settle = () => state === "network-error" ? no(new Error("network")) : ok({ ...live, state });
  }));
  const host = await setup();
  expect(host.textContent).not.toContain("draft-only");
  expect(host.querySelector("[role=status]")?.textContent).toContain("Проверяем публикацию");
  await act(async () => settle());
  await until(() => expect(host.textContent).toContain(state === "requires_update" ? "Обновите модули" : "Рабочий кабинет недоступен"));
  expect(host.textContent).not.toContain("draft-only");
  expect(host.querySelector("input")).toBeNull();
  if (state === "requires_update") expect(host.querySelector('a[href*="view=modules"]')).not.toBeNull();
});

it("offers the real app and requires explicit confirmation, reusing the operation after a lost response", async () => {
  vi.mocked(getLiveManagement).mockResolvedValue(live);
  vi.mocked(confirmLiveAdmin).mockRejectedValueOnce(new Error("timeout"))
    .mockResolvedValueOnce({ publication_id: "release-a", admin_count: 1 });
  const host = await setup();
  await until(() => expect(host.querySelector("input")).not.toBeNull());
  expect(host.textContent).not.toContain("draft-only");
  expect(host.querySelector<HTMLAnchorElement>('a[href^="https://max.ru/"]')?.href).toBe(live.max_url);
  const field = host.querySelector("input")!;
  const button = host.querySelector<HTMLButtonElement>('[type="submit"]')!;
  expect(button.disabled).toBe(true);
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, "ab12".repeat(4));
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(confirmLiveAdmin).not.toHaveBeenCalled();
  expect(button.disabled).toBe(false);
  const post = () => host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  await act(async () => { post(); });
  expect(host.querySelector("[role=alert]")).not.toBeNull();
  await act(async () => { post(); });
  await until(() => expect(host.textContent).toContain("Доступ подтверждён"));
  const calls = vi.mocked(confirmLiveAdmin).mock.calls;
  expect(calls).toHaveLength(2);
  expect(calls[0]).toEqual(calls[1]);
  expect(calls[0][1].publication_id).toBe("release-a");
  expect(host.querySelector("input")).toBeNull();
});

it("reads live admin assignments on demand and revokes only the one the owner confirmed", async () => {
  vi.mocked(getLiveManagement).mockResolvedValue({ ...live, admin_count: 2 });
  const first = { reference: "a".repeat(64), display_name: "Анна", id_suffix: "0123" };
  const second = { reference: "b".repeat(64), display_name: null, id_suffix: "9224" };
  vi.mocked(getLiveAdmins).mockImplementation(async (_project, publication, cursor) =>
    ({ publication_id: publication, admins: cursor ? [second] : [first], next_cursor: cursor ? null : "cursor" }));
  vi.mocked(revokeLiveAdmin).mockResolvedValue({ publication_id: "release-a", admin_count: 1 });
  const host = await setup();
  const button = (text: string) => [...host.querySelectorAll("button")].find(b => b.textContent === text);
  await until(() => expect(button("Администраторы (2)")).toBeDefined());
  expect(getLiveAdmins).not.toHaveBeenCalled();
  await act(async () => button("Администраторы (2)")!.click());
  await until(() => expect(button("Показать ещё")).toBeDefined());
  await act(async () => button("Показать ещё")!.click());
  const select = () => host.querySelector<HTMLButtonElement>('[aria-label="Снять доступ у MAX ··· 9224"]');
  await until(() => expect(select()).not.toBeNull());
  await act(async () => select()!.click());
  expect(revokeLiveAdmin).not.toHaveBeenCalled();
  await act(async () => button("Отмена")!.click());
  expect(button("Подтвердить отзыв")).toBeUndefined();
  await act(async () => select()!.click());
  await act(async () => button("Подтвердить отзыв")!.click());
  expect(revokeLiveAdmin).toHaveBeenCalledExactlyOnceWith("project", {
    publication_id: "release-a", reference: second.reference, operation_id: expect.any(String),
  });
  await until(() => expect(host.textContent).toContain("Доступ администратора отозван"));
});

it("links instructions and errors, blocks malformed codes and locks the form during confirmation", async () => {
  vi.mocked(getLiveManagement).mockResolvedValue(live);
  let reject!: (error: Error) => void;
  vi.mocked(confirmLiveAdmin).mockImplementationOnce(() => new Promise((_, fail) => { reject = fail; }));
  const host = await setup();
  await until(() => expect(host.querySelector("input")).not.toBeNull());
  const field = host.querySelector("input")!;
  const submit = host.querySelector<HTMLButtonElement>("button[type=submit]")!;
  const descriptions = () => field.getAttribute("aria-describedby")!.split(" ")
    .map(id => host.querySelector('[id="' + id + '"]')?.textContent).join(" ");
  const type = async (text: string) => act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, text);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  });
  expect(host.querySelector("label")?.htmlFor).toBe(field.id);
  expect(descriptions()).toContain("10 минут");
  expect(host.querySelector('a[href*="section=refunds"]')?.textContent).toContain("Возвраты платежей");
  expect(submit.disabled).toBe(true);
  await type("wrong");
  expect(descriptions()).toContain("16 символов");
  expect(submit.disabled).toBe(true);
  expect(confirmLiveAdmin).not.toHaveBeenCalled();
  await type(" ABCD0123ABCD0123 ");
  expect(submit.disabled).toBe(false);
  await act(async () => {
    host.querySelector("form")!.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
  });
  expect(submit.disabled && field.disabled).toBe(true);
  expect(host.querySelector("form")?.getAttribute("aria-busy")).toBe("true");
  await act(async () => reject(new ApiError(409, { code: "conflict", message: "Срок действия кода истёк" })));
  await until(() => expect(descriptions()).toContain("Срок действия кода истёк"));
  expect(field.getAttribute("aria-invalid")).toBe("true");
  expect(submit.disabled).toBe(false);
  await type("");
  expect(descriptions()).not.toContain("истёк");
  expect(submit.disabled).toBe(true);
});


it("only exchanges a desktop code for the active release and keeps tickets out of URLs", async () => {
  vi.mocked(getLiveManagement).mockResolvedValue({ ...live, admin_count: 1, desktop_available: true });
  vi.mocked(loginLiveDesktop).mockResolvedValue({ ticket: "b".repeat(64) });
  const forms: string[] = [];
  const spy = vi.spyOn(HTMLFormElement.prototype, "submit").mockImplementation(function(this: HTMLFormElement) {
    forms.push(this.action);
    if (this.action.endsWith("/open")) expect(new FormData(this).get("ticket")).toBe("b".repeat(64));
  });
  try {
    const host = await setup();
    await until(() => expect(host.querySelector("iframe")).not.toBeNull());
    const field = host.querySelector<HTMLInputElement>('input[type=password]')!;
    const login = field.form!;
    expect(host.querySelector("iframe")!.hidden).toBe(true);
    for (const code of ["a".repeat(16), "b".repeat(20)]) {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(field, code);
        field.dispatchEvent(new Event("input", { bubbles:true }));
      });
      await act(async () => { login.dispatchEvent(new Event("submit", { bubbles:true, cancelable:true })); });
    }
    expect(loginLiveDesktop).toHaveBeenCalledExactlyOnceWith("project", "release-a", "b".repeat(20));
    expect(confirmLiveAdmin).not.toHaveBeenCalled();
    expect(host.innerHTML).not.toContain("b".repeat(64));
    const frame = host.querySelector("iframe")!;
    document.body.append(host);
    const notifyReady = async (origin: string) => act(async () => {
      window.dispatchEvent(new MessageEvent("message", {
        origin, source: frame.contentWindow, data: { type: "yleum:admin-ready" },
      }));
    });
    await notifyReady("https://other.test");
    expect(frame.hidden).toBe(true);
    await notifyReady("https://example.test");
    expect(frame.hidden).toBe(false);
    expect(document.activeElement).toBe(frame);
    host.remove();
    await act(async () => { Array.from(host.querySelectorAll("button")).find(b=>b.textContent==="Выйти из кабинета")!.click(); });
    expect(forms).toEqual(["https://example.test/api/omnia/desktop/open","https://example.test/api/omnia/desktop/close"]);
  } finally { spy.mockRestore(); }
});
