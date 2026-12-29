import { act } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { AdminControlCenter } from "@/components/account/AdminControlCenter";
import type { AdminUser, AdminAuditEvent } from "@/lib/api/admin";

vi.mock("@/lib/api/mocks", () => ({ USE_MOCKS: false }));
const person: AdminUser = {
  id: "person",
  email: "person@example.test",
  role: "user",
  is_admin: false,
  status: "suspended",
  email_verified_at: null,
  manual_review_eligible: false,
  manual_verified_at: null,
  phone_verified: false,
  created_at: "2026-09-07T00:00:00Z",
  last_login_at: null,
  wallet_balance_rub: "1250",
};
const eligible: AdminUser = { ...person, status: "active", email_verified_at: "2026-09-07", manual_review_eligible: true };
const self: AdminUser = { ...eligible, id: "self", email: "admin@example.test", role: "admin", is_admin: true, phone_verified: true };
const event: AdminAuditEvent = { id: "event", actor_email: self.email, target_email: person.email, action: "admin.user.update", details: { before: { role: "user", status: "active" }, after: { role: "admin", status: "suspended" }, note: "Manual review" }, created_at: "2026-09-07T12:00:00Z" };
let people: AdminUser[], auditEvents: AdminAuditEvent[], requests: { path: string; method: string; body: unknown }[], auditError: boolean;
let respondMutation: (path: string, body: Record<string, unknown>) => Promise<Response>;
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  window.history.replaceState({}, "", "/admin/max");
  people = [self, person]; requests = []; auditError = false;
  auditEvents = [event];
  respondMutation = async (path, body) => {
    if (!path.startsWith("/api/admin/users/")) throw new Error(`Unexpected mutation ${path}`);
    const updated = { ...person, ...body } as AdminUser;
    people = people.map(user => user.id === person.id ? updated : user);
    return Response.json(updated);
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    // Same-origin requests are relative ("/api/..."), so resolve like a browser.
    const path = new URL(url, window.location.origin).pathname;
    if (init?.method && init.method !== "GET") {
      const body = JSON.parse(String(init.body)); requests.push({ path, method: init.method, body }); return respondMutation(path, body);
    }
    if (path === "/api/admin/users") return Response.json(people);
    if (path === "/api/admin/audit") return auditError ? Promise.reject(new Error("Audit unavailable")) : Response.json(auditEvents);
    throw new Error(`Unexpected endpoint ${path}`);
  }));
});
afterEach(() => vi.unstubAllGlobals());
async function mount(currentPhoneVerified = true) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } });
  const container = document.createElement("div"); document.body.append(container); const root = createRoot(container);
  await act(async () => root.render(<QueryClientProvider client={client}><AdminControlCenter currentUserId={self.id} currentPhoneVerified={currentPhoneVerified} /></QueryClientProvider>));
  return async () => { await act(async () => root.unmount()); client.clear(); container.remove(); };
}
const wait = async (check: () => void) => { await act(async () => { await vi.waitFor(check); }); };
function button(text: string) { return [...document.querySelectorAll<HTMLButtonElement>("button")].find(item => item.textContent?.trim() === text)!; }
async function click(text: string) { await act(async () => button(text).click()); }
async function fill(selector: string, value: string) {
  const input = document.querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
  expect(input).not.toBeNull();
  const prototype = input instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  await act(async () => { Object.getOwnPropertyDescriptor(prototype, "value")!.set!.call(input, value); input.dispatchEvent(new Event("input", { bubbles: true })); });
}
async function openActions(email: string) {
  const trigger = document.querySelector<HTMLButtonElement>(`button[aria-label="Действия с аккаунтом ${email}"]`)!;
  expect(trigger).not.toBeNull();
  await act(async () => { trigger.focus(); trigger.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
  await wait(() => expect(document.querySelector('[role="menu"]')).not.toBeNull());
}
function menuItem(text: string) { return [...document.querySelectorAll<HTMLElement>('[role="menuitem"]')].find(item => item.textContent?.includes(text))!; }

it("keeps account identity, roles, statuses and balance in labelled table cells and filters real records", async () => {
  const close = await mount();
  try {
    await wait(() => expect(document.querySelectorAll("tbody tr")).toHaveLength(2));
    expect(document.querySelector('table[aria-label="Аккаунты"]')).not.toBeNull();
    const row = [...document.querySelectorAll("tbody tr")].find(item => item.textContent?.includes(person.email))!;
    expect(row.querySelector('[headers="admin-users-status"]')?.textContent).toContain("Приостановлен");
    expect(row.querySelector('[headers="admin-users-balance"]')?.textContent).toMatch(/1\s250/);
    await fill('[aria-label="Поиск аккаунтов"]', person.email);
    expect(document.querySelectorAll("tbody tr")).toHaveLength(1);
    await fill('[aria-label="Поиск аккаунтов"]', "no-such-user");
    expect(document.body.textContent).toContain("Ничего не найдено");
    expect(requests).toEqual([]);
  } finally { await close(); }
});

it("opens a non-mutating action menu and keeps self-demotion and self-suspension disabled", async () => {
  people = [{ ...self, manual_verified_at: "2026-09-07T12:00:00Z" }, person];
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain(self.email)); await openActions(self.email);
    expect(menuItem("Снять права").getAttribute("aria-disabled")).toBe("true");
    expect(menuItem("Приостановить").getAttribute("aria-disabled")).toBe("true");
    expect(menuItem("Отозвать ручное подтверждение")).toBeUndefined();
    expect(requests).toEqual([]);
  } finally { await close(); }
});

it("labels the actual server deletion_pending status without treating it as active", async () => {
  people = [{ ...person, status: "deletion_pending" }]; const close = await mount();
  try {
    await wait(() => expect(document.querySelector('[headers="admin-users-status"]')?.textContent).toContain("Удаление запрошено"));
    expect(document.querySelector('[headers="admin-users-status"]')?.textContent).not.toContain("Активен");
  } finally { await close(); }
});

it.each([
  ["Подтвердить email", { email_verified: true }],
  ["Восстановить", { status: "active" }],
] as const)("keeps the existing %s mutation contract", async (label, body) => {
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain(person.email)); await openActions(person.email);
    await act(async () => menuItem(label).click());
    expect(requests).toEqual([{ path: "/api/admin/users/person", method: "PATCH", body }]);
  } finally { await close(); }
});

it("submits only the selected account action and prevents duplicate changes while pending", async () => {
  let finish!: (response: Response) => void; respondMutation = () => new Promise(resolve => { finish = resolve; });
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain(person.email)); await openActions(person.email);
    expect(requests).toHaveLength(0);
    await act(async () => menuItem("Сделать админом").click());
    expect(requests).toEqual([{ path: "/api/admin/users/person", method: "PATCH", body: { role: "admin" } }]);
    expect(document.querySelector<HTMLButtonElement>(`button[aria-label="Действия с аккаунтом ${person.email}"]`)!.disabled).toBe(true);
    await act(async () => finish(Response.json({ ...person, role: "admin", is_admin: true })));
  } finally { await close(); }
});

it("confirms registration through the dedicated endpoint and records the reason in the audit tab", async () => {
  people = [eligible];
  let complete!: () => void;
  const gate = new Promise<void>(resolve => { complete = resolve; });
  const timestamp = "2026-09-07T12:00:00Z";
  respondMutation = async (_path, body) => {
    await gate;
    const updated = { ...eligible, manual_verified_at: timestamp };
    people = [updated];
    auditEvents = [{ ...event, action: "registration.approve", details: { note: String(body.note) } }];
    return Response.json(updated);
  };
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain(person.email));
    await openActions(person.email);
    const menu = document.querySelector('[role="menu"]')!;
    expect(document.getElementById(menu.getAttribute("aria-labelledby")!)?.getAttribute("aria-label"))
      .toBe(`Действия с аккаунтом ${person.email}`);
    await act(async () => menuItem("Подтвердить регистрацию вручную").click());
    await wait(() => expect(document.activeElement).toBe(document.querySelector("textarea")));
    expect(document.querySelector('[role="dialog"]')?.textContent).toContain("доступ в Studio");
    expect(button("Подтвердить").disabled).toBe(true);
    await fill("textarea", "  abc  ");
    expect(button("Подтвердить").disabled).toBe(true);
    await fill("textarea", "a".repeat(301));
    expect(button("Подтвердить").disabled).toBe(true);
    expect(requests).toEqual([]);
    await fill("textarea", "🙂".repeat(300));
    expect(button("Подтвердить").disabled).toBe(false);
    const note = "Проверен запрос пользователя";
    await fill("textarea", `  ${note}  `);
    const submit = button("Подтвердить");
    await act(async () => { submit.click(); submit.click(); });
    expect(requests).toEqual([{
      path: "/api/admin/users/person/registration-verification",
      method: "POST",
      body: { approved: true, note },
    }]);
    expect(button("Сохраняем…").disabled).toBe(true);
    await act(async () => complete());
    await wait(() => expect(document.querySelector('[role="dialog"]')).toBeNull());
    await wait(() => expect(document.activeElement?.getAttribute("aria-label")).toBe(`Действия с аккаунтом ${person.email}`));
    const row = document.querySelector("tbody tr")!;
    expect(row.textContent).toContain("Регистрация подтверждена вручную");
    expect(row.textContent).toContain("Телефон не подтверждён");
    await click("Журнал");
    await wait(() => expect(document.body.textContent).toContain(note));
    expect(document.body.textContent).toContain("Регистрация подтверждена вручную");
  } finally { await close(); }
});

it("revokes a manual confirmation after SMS verification even if the account is ineligible for approval", async () => {
  const verified = { ...eligible, phone_verified: true, manual_verified_at: "2026-09-07T12:00:00Z", manual_review_eligible: false };
  people = [verified];
  respondMutation = async () => {
    const updated = { ...verified, manual_verified_at: null };
    people = [updated];
    return Response.json(updated);
  };
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain("Регистрация подтверждена вручную"));
    await openActions(person.email);
    await act(async () => menuItem("Отозвать ручное подтверждение").click());
    await fill("textarea", "Пользователь подтвердил телефон");
    await click("Отозвать");
    expect(requests).toEqual([{
      path: "/api/admin/users/person/registration-verification",
      method: "POST",
      body: { approved: false, note: "Пользователь подтвердил телефон" },
    }]);
    await wait(() => expect(document.querySelector('[role="dialog"]')).toBeNull());
    expect(document.querySelector("tbody tr")?.textContent).toContain("Телефон подтверждён");
    expect(document.querySelector("tbody tr")?.textContent).not.toContain("Регистрация подтверждена вручную");
  } finally { await close(); }
});

it.each([
  ["unverified email", { email_verified_at: null }, true],
  ["a legacy email verification timestamp without proven ownership", { manual_review_eligible: false }, true],
  ["suspended account", { status: "suspended" }, true],
  ["an account with a verified phone", { phone_verified: true }, true],
  ["the administrator's own account", { id: self.id }, true],
  ["an administrator without a verified phone", {}, false],
  ["an API response without eligibility", { manual_review_eligible: undefined }, true],
  ["a legacy API response", { phone_verified: undefined, manual_verified_at: undefined, manual_review_eligible: undefined }, true],
] as const)("hides the registration action for %s", async (_name, changes, actorPhoneVerified) => {
  people = [{ ...eligible, ...changes } as AdminUser];
  const close = await mount(actorPhoneVerified);
  try {
    await wait(() => expect(document.body.textContent).toContain(person.email));
    await openActions(person.email);
    expect(menuItem("Подтвердить регистрацию вручную")).toBeUndefined();
    expect(menuItem("Отозвать ручное подтверждение")).toBeUndefined();
    expect(requests).toEqual([]);
  } finally { await close(); }
});

it("keeps the reason and shows the server error when confirmation fails", async () => {
  people = [eligible];
  respondMutation = async () => Response.json({ error: { code: "conflict", message: "Состояние аккаунта изменилось" } }, { status: 409 });
  const close = await mount();
  try {
    await wait(() => expect(document.body.textContent).toContain(person.email));
    await openActions(person.email);
    await act(async () => menuItem("Подтвердить регистрацию вручную").click());
    const note = "Проверен запрос";
    await fill("textarea", note);
    await click("Подтвердить");
    await wait(() => expect(document.querySelector('[role="dialog"] [role="alert"]')?.textContent).toContain("Состояние аккаунта изменилось"));
    expect(document.querySelector("textarea")?.value).toBe(note);
    expect(document.querySelector("tbody tr")?.textContent).not.toContain("Регистрация подтверждена вручную");
    await click("Отмена");
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  } finally { await close(); }
});

it("offers retry for failed audit loading and renders real actor, target and change after retry", async () => {
  auditError = true; const close = await mount();
  try {
    await click("Журнал"); await wait(() => expect(document.body.textContent).toContain("Журнал не загрузился"));
    expect(button("Повторить")).toBeDefined(); expect(document.body.textContent).not.toContain("Изменений пока нет");
    auditError = false; await click("Повторить");
    await wait(() => expect(document.querySelector('table[aria-label="Журнал изменений"]')).not.toBeNull());
    expect(document.querySelector("tbody")!.textContent).toContain(person.email);
    expect(document.querySelector("tbody")!.textContent).toContain(self.email);
    expect(document.querySelector("tbody")!.textContent).toContain(event.details.note);
  } finally { await close(); }
});

it.each([
  ["business.verify", "Организация подтверждена"],
  ["creator.subscription.lifetime_business.bootstrap", "Активирован бессрочный тариф Business"],
  ["account.update", "Аккаунт обновлён"],
  ["registration.revoke", "Ручное подтверждение регистрации отозвано"],
  ["future.event", "future.event"],
])("uses a readable label for %s while preserving unknown audit events", async (action, label) => {
  auditEvents = [{ ...event, action, details: { before: {}, after: {}, note: "Existing record" } }];
  const close = await mount();
  try {
    await click("Журнал");
    await wait(() => expect(document.querySelector('table[aria-label="Журнал изменений"]')).not.toBeNull());
    const cell = document.querySelector('[headers="admin-audit-changes"]')!;
    expect(cell.textContent).toContain(label);
    expect(cell.textContent).toContain("Existing record");
    if (action !== label) expect(cell.textContent).not.toContain(action);
    expect(requests).toEqual([]);
  } finally { await close(); }
});

it("supports keyboard tab navigation with one selected tab and its labelled panel", async () => {
  const close = await mount();
  try {
    const first = document.querySelector<HTMLButtonElement>('[role="tab"][aria-selected="true"]'); expect(first).not.toBeNull();
    await act(async () => { first!.focus(); first!.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true })); });
    const selected = document.querySelector('[role="tab"][aria-selected="true"]')!;
    expect(selected.textContent).toBe("Журнал"); expect(document.activeElement).toBe(selected);
    expect(document.querySelector('[role="tabpanel"]')!.getAttribute("aria-labelledby")).toBe(selected.id);
  } finally { await close(); }
});
