import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { createModuleProject, installModuleProject, type ModuleProject } from "@/lib/api/max-module-projects";
import { MaxModuleComposer } from "./MaxModuleComposer";

const push = vi.hoisted(() => vi.fn());
vi.mock("next/navigation", () => ({ useRouter: () => ({ push }) }));
vi.mock("./MaxStudioHeader", () => ({ MaxStudioHeader: () => null }));
vi.mock("@/lib/api/max-module-projects", async importOriginal => ({
  ...await importOriginal<typeof import("@/lib/api/max-module-projects")>(),
  createModuleProject: vi.fn(),
  installModuleProject: vi.fn(),
}));

it("shows a customer preview first and opens the real installation workspace after creating the project", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const project: ModuleProject = {
    id: "cafe-preview", name: "Кофе рядом", state: "pending",
    composition: { preset: "cafe", modules: ["catalog", "cart", "orders", "booking", "payments", "analytics"], integrations: [] },
  };
  vi.mocked(createModuleProject).mockResolvedValue(project);
  vi.mocked(installModuleProject).mockResolvedValue({ ...project, state: "preparing" });
  const client = new QueryClient();
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  const button = (name: string) => [...host.querySelectorAll("button")].find(node => node.textContent?.trim() === name);
  try {
    await act(async () => root.render(<QueryClientProvider client={client}>
      <MaxModuleComposer email="owner@example.test" ownerKey="composer-flow-fixture" />
    </QueryClientProvider>));
    const name = host.querySelector<HTMLInputElement>("#module-project-name")!;
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(name, project.name);
      name.dispatchEvent(new Event("input", { bubbles: true }));
    });
    expect(host.querySelectorAll('[aria-labelledby^="preview-role-"]')).toHaveLength(1);
    expect(host.querySelector("[data-role=customer] header")?.textContent).toBe(project.name);
    await act(async () => button("К предпросмотру")?.click());
    expect(host.querySelector("h1")?.textContent).toBe("Ваше приложение в действии");
    expect(createModuleProject).not.toHaveBeenCalled();
    expect(button("Собрать приложение")?.disabled).toBe(false);
    await act(async () => button("Собрать приложение")?.click());
    expect(createModuleProject).toHaveBeenCalledExactlyOnceWith({
      name: project.name, composition: project.composition, request_id: expect.any(String),
    });
    expect(installModuleProject).toHaveBeenCalledExactlyOnceWith(project.id);
    expect(push).toHaveBeenCalledExactlyOnceWith("/max/modules/cafe-preview?view=app");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    client.clear();
  }
});
