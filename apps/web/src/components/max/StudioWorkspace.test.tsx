import { act } from "react";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api/client";
import { DESIGN_ALLOWANCE_CHANGED } from "@/lib/api/design-allowance";
import { ConstructorNavigation } from "./ConstructorNavigation";
import { StudioWorkspace } from "./StudioWorkspace";

vi.mock("@/app/(auth)/actions", () => ({ logoutAction: vi.fn() }));

const origin = "https://yleum.ru";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  document.body.replaceChildren();
});

it("exposes one entry to the Studio application list", () => {
  document.body.innerHTML = renderToStaticMarkup(<ConstructorNavigation current="studio" />);
  const links = document.querySelectorAll("nav a");
  expect(links).toHaveLength(1);
  expect(links[0].getAttribute("href")).toBe("/max");
  expect(links[0].getAttribute("aria-current")).toBe("page");
  expect(links[0].textContent).toBe("Мои приложения");
});

it("uses a fixed URL, rejects stale or unrelated signals and allows retry", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const signal = (source: Window | null, from = origin, data = "yleum:studio:ready") =>
    act(() => { window.dispatchEvent(new MessageEvent("message", { origin: from, source, data })); });
  try {
    await act(async () => root.render(<StudioWorkspace email="tester@example.org" />));
    const first = host.querySelector("iframe")!;
    expect(first.src).toBe(origin + "/studio/?entry=yleum");
    expect(first.getAttribute("referrerpolicy")).toBe("no-referrer");
    const old = first.contentWindow;
    await signal(old, "https://example.org");
    await signal(window);
    await signal(old, origin, "other");
    expect(first.style.visibility).toBe("hidden");
    await act(async () => { vi.advanceTimersByTime(15000); });
    const second = host.querySelector("iframe")!;
    expect(second).not.toBe(first);
    expect(host.querySelector("main button")).toBeNull();
    await signal(old);
    expect(second.style.visibility).toBe("hidden");
    await act(async () => { vi.advanceTimersByTime(15000); });
    expect(host.querySelector("iframe")).toBe(second);
    expect(host.querySelector("main button")?.textContent).toContain("ещё раз");
    await act(async () => { host.querySelector<HTMLButtonElement>("main button")!.click(); });
    const fresh = host.querySelector("iframe")!;
    expect(fresh).not.toBe(first);
    await signal(old);
    expect(fresh.style.visibility).toBe("hidden");
    await signal(fresh.contentWindow);
    await act(async () => { vi.advanceTimersByTime(16000); });
    expect(fresh.style.visibility).toBe("visible");
    expect(host.querySelector("[role=status]")).toBeNull();
  } finally {
    await act(async () => root.unmount());
  }
});

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));

it("delivers the one-time ticket only to the requesting Yleum frame", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  vi.useFakeTimers();
  vi.mocked(apiFetch).mockResolvedValue({ ticket: "single-use" });
  try {
    await act(async () => root.render(<StudioWorkspace email="tester@example.org" editor="1234567890abcdef" />));
    const frame = host.querySelector("iframe")!;
    const child = frame.contentWindow!;
    const send = vi.spyOn(child, "postMessage").mockImplementation(() => {});
    const ask = (source: Window, from: string) =>
      window.dispatchEvent(new MessageEvent("message", { origin: from, source, data: "yleum:studio:auth" }));
    await act(async () => { ask(window, origin); ask(child, "https://example.org"); ask(child, "https://studio.dev.yleum.ru"); });
    expect(apiFetch).not.toHaveBeenCalled();
    await act(async () => { ask(child, origin); ask(child, origin); });
    expect(apiFetch).toHaveBeenCalledTimes(1);
    expect(send).toHaveBeenCalledWith({
      type: "yleum:studio:ticket", ticket: "single-use", editor: "1234567890abcdef", sharedHeader: true,
    }, origin);
    expect(frame.src).not.toContain("single-use");
    await act(async () => { vi.advanceTimersByTime(16000); });
    expect(host.querySelector("iframe")).toBe(frame);
    expect(host.querySelector("main button")).not.toBeNull();
    expect(apiFetch).toHaveBeenCalledTimes(1);
  } finally {
    await act(async () => root.unmount());
  }
});

it("returns a merchant attempt to its frame and clears it only after that frame finishes", async () => {
  const attempt = "ea399d82-6afc-41de-ada7-edefe36d3691";
  const initial = window.location.href;
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  vi.mocked(apiFetch).mockClear();
  vi.mocked(apiFetch).mockResolvedValue({ ticket: "single-use" });
  window.history.replaceState(null, "", "/max?editor=1234567890abcdef&yookassa=" + attempt);
  try {
    await act(async () => root.render(
      <StudioWorkspace email="tester@example.org" editor="1234567890abcdef" yookassa={attempt} />,
    ));
    const child = host.querySelector("iframe")!.contentWindow!;
    const send = vi.spyOn(child, "postMessage").mockImplementation(() => {});
    const message = (source: Window, data: unknown) => window.dispatchEvent(new MessageEvent("message", {
      origin, source, data,
    }));
    await act(async () => { message(child, "yleum:studio:auth"); });
    expect(send).toHaveBeenCalledWith(expect.objectContaining({ yookassa: attempt }), origin);
    const reply = { type: "yleum:studio:yookassa-finished", attempt };
    message(window, reply);
    message(child, { ...reply, attempt: "unrelated" });
    expect(window.location.search).toContain(attempt);
    message(child, reply);
    expect(window.location.search).toBe("?editor=1234567890abcdef");
  } finally {
    window.history.replaceState(null, "", initial);
    await act(async () => root.unmount());
  }
});

it("bridges only invalidations from the ready, trusted frame and tears down its listener", async () => {
  const post = vi.fn();
  const close = vi.fn();
  const bus = new EventTarget();
  vi.stubGlobal("BroadcastChannel", class {
    postMessage = post;
    close = close;
    addEventListener = bus.addEventListener.bind(bus);
    removeEventListener = bus.removeEventListener.bind(bus);
  });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const changed = DESIGN_ALLOWANCE_CHANGED;
  try {
    await act(async () => root.render(<StudioWorkspace email="tester@example.org" />));
    const child = host.querySelector("iframe")!.contentWindow!;
    const send = vi.spyOn(child, "postMessage").mockImplementation(() => {});
    const receive = (source: Window, from: string, data: unknown = changed) =>
      window.dispatchEvent(new MessageEvent("message", { origin: from, source, data }));
    receive(child, origin);
    await act(async () => { receive(child, origin, "yleum:studio:ready"); });
    receive(window, origin);
    receive(child, "https://example.org");
    receive(child, origin, { remaining: 100 });
    expect(post).not.toHaveBeenCalled();
    receive(child, origin);
    expect(post).toHaveBeenCalledExactlyOnceWith(changed);
    bus.dispatchEvent(new MessageEvent("message", { data: { remaining: 0 } }));
    expect(send).not.toHaveBeenCalled();
    bus.dispatchEvent(new MessageEvent("message", { data: changed }));
    expect(send).toHaveBeenCalledExactlyOnceWith(changed, origin);
  } finally {
    await act(async () => root.unmount());
  }
  expect(close).toHaveBeenCalledTimes(1);
});

it("keeps plan navigation on Yleum and sends notifications only to the signed-in Studio frame", async () => {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  vi.mocked(apiFetch).mockResolvedValue({ ticket: "single-use" });
  try {
    await act(async () => root.render(<StudioWorkspace email="tester@example.org" />));
    const child = host.querySelector("iframe")!.contentWindow!;
    const send = vi.spyOn(child, "postMessage").mockImplementation(() => {});
    const receive = (data: unknown, from = origin, source: Window = child) =>
      act(async () => { window.dispatchEvent(new MessageEvent("message", { origin: from, source, data })); });
    const header = { type: "yleum:studio:header", plan: "Pro" };
    const plan = () => host.querySelector("header .max-studio-plan");
    await receive(header);
    await receive("yleum:studio:auth");
    await receive(header, "https://example.org");
    await receive(header, origin, window);
    await receive({ ...header, plan: {} });
    await receive("yleum:studio:ready");
    expect(plan()).toBeNull();
    await receive(header);
    expect(host.querySelectorAll("header")).toHaveLength(1);
    expect(plan()?.getAttribute("href")).toBe("/billing/plan");
    expect(plan()?.getAttribute("aria-label")).toBe("Тариф Pro");
    host.querySelector<HTMLButtonElement>('header [aria-label="Уведомления"]')!.click();
    expect(send).toHaveBeenLastCalledWith("yleum:studio:notifications", origin);
    await receive({ ...header, plan: "Business" });
    expect(plan()?.getAttribute("aria-label")).toBe("Тариф Business");
    await receive("yleum:studio:failed");
    expect(plan()).toBeNull();
  } finally {
    await act(async () => root.unmount());
  }
});
