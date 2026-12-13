import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { apiFetch } from "@/lib/api/client";
import { createProject } from "@/lib/api/projects";
import { DemoEntryError, startGuestProject } from "@/lib/demo-guest";

vi.mock("@/lib/api/client", () => ({ apiFetch: vi.fn() }));
vi.mock("@/lib/api/projects", () => ({ createProject: vi.fn() }));

beforeEach(() => {
  vi.stubGlobal("navigator", { locks: { request: (_name: string, action: () => Promise<string>) => action() } });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.resetAllMocks();
  sessionStorage.clear();
});

it("opens an isolated MAX editor without putting the brief in the URL", async () => {
  vi.mocked(apiFetch).mockResolvedValue({ id: "a", is_anon: true });
  vi.mocked(createProject).mockResolvedValue({ id: "p", owner_id: "a" } as Awaited<ReturnType<typeof createProject>>);
  const brief = "Создай трекер пробежек с названием «Темп». Сделай график за месяц.";
  const href = await startGuestProject(brief);
  expect(apiFetch).toHaveBeenCalledWith("/api/auth/demo-guest", {
    method: "POST", cache: "no-store", signal: expect.any(AbortSignal),
  });
  expect(createProject).toHaveBeenCalledWith({ template: "max_miniapp", name: "Темп" });
  expect(href).toBe("/max/p?starter=1");
  expect(sessionStorage.getItem("omnia:max:starter:p")).toBe(brief);
});

it("aborts a stalled guest request before a tab can lose its session lease", async () => {
  vi.useFakeTimers();
  try {
    vi.mocked(apiFetch).mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(new Error("timeout")));
    }));
    const pending = expect(startGuestProject("Сделай трекер")).rejects.toThrow("timeout");
    await vi.advanceTimersByTimeAsync(20_000);
    await pending;
    expect(createProject).not.toHaveBeenCalled();
  } finally {
    vi.useRealTimers();
  }
});

it("leaves the session untouched without any way to coordinate tabs", async () => {
  vi.stubGlobal("navigator", {});
  vi.stubGlobal("indexedDB", undefined);
  await expect(startGuestProject("Сделай трекер")).rejects.toThrow(DemoEntryError);
  expect(apiFetch).not.toHaveBeenCalled();
});

it("does not create a project for another account after a session change", async () => {
  vi.mocked(apiFetch).mockResolvedValue({ id: "owner", is_anon: false });
  await expect(startGuestProject("Сделай трекер")).rejects.toThrow(DemoEntryError);
  expect(createProject).not.toHaveBeenCalled();
});

it("does not forward the brief across a changed cookie", async () => {
  vi.mocked(apiFetch).mockResolvedValue({ id: "a", is_anon: true });
  vi.mocked(createProject).mockResolvedValue({ id: "p", owner_id: "b" } as Awaited<ReturnType<typeof createProject>>);
  await expect(startGuestProject("Сделай трекер")).rejects.toThrow(DemoEntryError);
  expect(sessionStorage.getItem("omnia:max:starter:p")).toBeNull();
});
