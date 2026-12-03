import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { installModuleProject, moduleProjectQueryKey, type ModuleProject } from "@/lib/api/max-module-projects";
import { MaxModuleProjectWorkspace } from "./MaxModuleProjectWorkspace";

vi.mock("next/navigation", () => ({ useSearchParams: () => new URLSearchParams() }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("./MaxLaunchPanel", () => ({ MaxLaunchPanel: () => null }));
vi.mock("./MaxModuleInterfaceEditor", () => ({ MaxModuleInterfaceEditor: () => null }));
vi.mock("./MaxModuleSettings", () => ({ MaxModuleAppearance: () => null, MaxModuleIntegrationSettings: () => null }));
vi.mock("./MaxModuleUpdate", () => ({ MaxModuleUpdate: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  installModuleProject: vi.fn(),
}));

it("waits through an active install and only offers continuation when it was interrupted", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe", name: "Кафе", state: "preparing", snapshot_id: "existing",
    composition: { preset: "cafe", modules: ["catalog"], integrations: [] },
  };
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const key = moduleProjectQueryKey(project.id);
  client.setQueryData(key, project);
  const install = vi.mocked(installModuleProject);
  install.mockResolvedValueOnce(project);
  const host = document.createElement("div");
  const root = createRoot(host);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleProjectWorkspace id={project.id} email="owner@example.test" />
    </QueryClientProvider>));
    expect(host.querySelector("[role=status]")?.textContent).toContain("Устанавливаем модули");
    expect(host.querySelector("[aria-current=step]")?.textContent).toBe("Установка модулей");
    expect(host.querySelector("button")).toBeNull();
    expect(install).not.toHaveBeenCalled();

    await act(async () => { client.setQueryData(key, { ...project, state: "interrupted" }); });
    const resume = host.querySelector("button");
    expect(resume?.textContent).toBe("Продолжить установку");
    await act(async () => { resume?.click(); });
    await act(async () => {
      await vi.waitFor(() => expect(host.querySelector("button")).toBeNull());
    });
    expect(install).toHaveBeenCalledExactlyOnceWith(project.id);

    await act(async () => { client.setQueryData(key, { ...project, state: "ready" }); });
    await vi.waitFor(async () => {
      await act(async () => {});
      expect(host.querySelector("nav")?.textContent ?? "").toContain("Модули и интеграции");
    });
  } finally {
    await act(async () => root.unmount());
    client.clear();
  }
});
