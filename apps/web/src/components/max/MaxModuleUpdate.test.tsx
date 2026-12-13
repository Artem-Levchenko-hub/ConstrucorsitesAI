import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { actOnModuleUpdate, moduleProjectQueryKey, moduleThemeQuery, prepareModuleUpdate, type ModuleProject } from "@/lib/api/max-module-projects";
import { MaxModuleUpdate } from "./MaxModuleUpdate";

vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  actOnModuleUpdate: vi.fn(),
  getModuleUpdate: vi.fn(),
  prepareModuleUpdate: vi.fn(),
}));

it("closes a blocked preparation before allowing a new update", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe",
    name: "Кафе",
    state: "ready",
    snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const operation = { id: "update", state: "needs_changes", can_cancel: true, can_apply: false,
    report: { blockers: ["Изменился состав данных."] } };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(["max-module-update", project.id], operation);
  const cancel = vi.mocked(actOnModuleUpdate);
  cancel.mockResolvedValueOnce({ ...operation, state: "cancelled", can_cancel: false } as
    Awaited<ReturnType<typeof actOnModuleUpdate>>);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleUpdate project={project} />
    </QueryClientProvider>));
    expect(host.textContent).toContain("Изменился состав данных.");
    expect(host.textContent).not.toContain("Проверить обновление модулей");
    const close = host.querySelector("button");
    expect(close?.textContent).toBe("Закрыть проверку");
    await act(async () => {
      close?.click();
      await vi.waitFor(() => expect(cancel).toHaveBeenCalledWith(project.id, operation, "cancel"));
    });
    await act(async () => {
      await vi.waitFor(() => expect(host.textContent).toContain("Проверить обновление модулей"));
    });
    const prepare = vi.mocked(prepareModuleUpdate);
    prepare.mockResolvedValueOnce({ ...operation, state: "checking" } as
      Awaited<ReturnType<typeof prepareModuleUpdate>>);
    const form = host.querySelector("form")!;
    expect(form.querySelector("button")?.disabled).toBe(false);
    await act(async () => {
      form.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
      await vi.waitFor(() => expect(prepare).toHaveBeenCalledExactlyOnceWith(project.id, {
        request_id: expect.any(String), expected_snapshot_id: project.snapshot_id, composition: project.composition,
      }));
    });
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});

it("refreshes the saved appearance capability after applying a module update", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "appearance-upgrade", name: "Кафе", state: "ready", snapshot_id: "old",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const themeKey = moduleThemeQuery(project.id).queryKey;
  const projectKey = moduleProjectQueryKey(project.id);
  const updateKey = ["max-module-update", project.id];
  client.setQueryData(themeKey, { supports_catalog: false });
  client.setQueryData(projectKey, project);
  client.setQueryData(updateKey, { id: "upgrade", state: "applying" });
  const root = createRoot(document.createElement("div"));
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleUpdate project={project} />
    </QueryClientProvider>));
    await act(async () => {
      client.setQueryData(updateKey, { id: "upgrade", state: "completed" });
    });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(client.getQueryState(themeKey)?.isInvalidated).toBe(true);
      expect(client.getQueryState(projectKey)?.isInvalidated).toBe(true);
    });
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});

it("runs a sample request without submitting the update and previews locked dependencies", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  vi.clearAllMocks();
  const project: ModuleProject = {
    id: "preview-update", name: "Ворса", state: "ready", snapshot_id: "current",
    composition: { preset: "retail", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  client.setQueryData(["max-module-update", project.id], null);
  const host = document.createElement("div");
  document.body.append(host);
  const submit = vi.fn();
  host.addEventListener("submit", submit);
  const root = createRoot(host);
  const dialog = () => document.querySelector<HTMLElement>('[role="dialog"]');
  const button = (scope: ParentNode, name: string) => [...scope.querySelectorAll("button")].find(item =>
    item.getAttribute("aria-label") === name || item.textContent?.trim() === name);
  const click = async (scope: ParentNode, name: string) => {
    const item = button(scope, name);
    expect(item?.disabled).toBe(false);
    await act(async () => item!.click());
  };
  const checkboxes = () => [...host.querySelectorAll<HTMLInputElement>('input[type="checkbox"]')];
  const option = (name: string) => checkboxes().find(input => input.getAttribute("aria-label") === name ||
    input.labels?.[0]?.textContent?.trim().startsWith(name));
  const selection = () => checkboxes().map(input => input.checked);

  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleUpdate project={project} />
    </QueryClientProvider>));
    await click(host, "Дополнительные модули");
    expect(option("Заявки")?.checked).toBe(false);
    const initialSelection = selection();
    await click(host, "Как работает модуль «Заявки»");
    const titleId = dialog()?.getAttribute("aria-labelledby");
    expect(document.getElementById(titleId ?? "")?.textContent).toContain("Заявки");
    expect(selection()).toEqual(initialSelection);
    await click(dialog()!, "Взять в работу");
    expect(dialog()?.textContent).toContain("В работе");
    await click(dialog()!, "Закрыть");
    expect(dialog()).toBeNull();
    expect(selection()).toEqual(initialSelection);

    await click(host, "Как работает модуль «Заявки»");
    await click(dialog()!, "Добавить модуль");
    expect(dialog()).toBeNull();
    expect(option("Заявки")?.checked).toBe(true);
    expect(option("Анкеты")?.checked).toBe(true);
    expect(option("Анкеты")?.disabled).toBe(true);

    const updatedSelection = selection();
    await click(host, "Как работает модуль «Анкеты»");
    expect(dialog()?.textContent).toContain("Анкеты");
    expect(button(dialog()!, "Добавить модуль")).toBeUndefined();
    await click(dialog()!, "Закрыть");
    expect(selection()).toEqual(updatedSelection);
    expect(submit).not.toHaveBeenCalled();
    expect(prepareModuleUpdate).not.toHaveBeenCalled();
    expect(actOnModuleUpdate).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
  }
});
