import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import MaxWorkspacePage from "@/app/(app)/max/[id]/page";
import MaxPublishPage from "@/app/(app)/max/[id]/publish/page";
import MaxModulesPage from "@/app/(app)/max/modules/page";
import MaxModuleProjectPage from "@/app/(app)/max/modules/[id]/page";
import MaxIntegrationsPage from "@/app/(app)/max/[id]/integrations/page";

const mocks = vi.hoisted(() => ({ getSession: vi.fn(), load: vi.fn(), project: vi.fn(), editor: vi.fn() }));
vi.mock("@/components/max/MaxWorkspaceShell", () => ({ MaxWorkspaceShell: mocks.editor }));
vi.mock("@/lib/auth-mock", () => ({
  getSession: mocks.getSession,
  getMaxAccessServer: vi.fn(async () => ({ can_create_project: true })),
}));
vi.mock("@/lib/max-project-server", () => ({ loadMaxProject: mocks.load }));
vi.mock("@/lib/api/server", () => ({ serverApiFetchResult: mocks.project }));
vi.mock("@/lib/api/mocks", () => ({ USE_MOCKS: false }));
vi.mock("next/navigation", () => ({
  redirect: (path: string) => { throw new Error(`redirect:${path}`); },
  notFound: () => { throw new Error("notFound"); },
}));

const project = { id: "owned", name: "Калькулятор", template: "max_miniapp" };
const params = Promise.resolve({ id: project.id });

beforeEach(() => {
  vi.resetAllMocks();
  mocks.getSession.mockResolvedValue({ email: "test@example.invalid" });
  mocks.project.mockResolvedValue({ ok: true, data: project });
  mocks.load.mockResolvedValue(project);
  mocks.editor.mockReturnValue(null);
});
afterEach(() => vi.unstubAllEnvs());

it.each([
  [{ data: "details" }, "/settings?tab=app&section=details"],
  [{ data: "policies", panel: "max" }, "/settings?tab=app&section=policies"],
  [{ data: "owner" }, "/settings?tab=app&section=owner"],
  [{ data: "content" }, "/catalog"],
  [{ panel: "max" }, "/integrations"],
  [{ panel: "publish" }, "/publish"],
  [{ panel: "hosting" }, "/publish"],
  [{ panel: "services", oauth: "conflict", integration: "moysklad" }, "/integrations?tab=services&oauth=conflict&integration=moysklad"],
  [{ panel: "services", oauth: ["conflict", "connected"], next: "https://example.invalid" }, "/integrations?tab=services"],
])("redirects saved editor link %j to its owner page", async (search, destination) => {
  await expect(MaxWorkspacePage({ params, searchParams: Promise.resolve(search) }))
    .rejects.toThrow(`redirect:/max/owned${destination}`);
  expect(mocks.project).toHaveBeenCalledWith("/api/projects/owned");
});

it("redirects module creation and module editors away on the demo", async () => {
  vi.stubEnv("MAX_DEMO_OPENCODE", "1");
  await expect(MaxModulesPage({ searchParams: Promise.resolve({ preset: "retail" }) }))
    .rejects.toThrow(/^redirect:\/max$/);
  await expect(MaxModuleProjectPage({ params })).rejects.toThrow(/^redirect:\/max$/);
  mocks.project.mockResolvedValueOnce({ ok: true, data: { ...project, source: "modules" } });
  await expect(MaxWorkspacePage({ params })).rejects.toThrow(/^redirect:\/max$/);
  expect(mocks.project).toHaveBeenCalledWith("/api/projects/owned");
});

it("keeps the module editor path on the main site", async () => {
  mocks.project.mockResolvedValueOnce({ ok: true, data: { ...project, source: "modules" } });
  await expect(MaxWorkspacePage({ params })).rejects.toThrow("redirect:/max/modules/owned");
});

it("never redirects a legacy link before owner admission", async () => {
  mocks.project.mockResolvedValueOnce({ ok: false, status: 403 });
  await expect(MaxWorkspacePage({ params, searchParams: Promise.resolve({ panel: "publish" }) }))
    .rejects.toThrow(/^redirect:\/max$/);
});

it.each([
  { label: "ordinary chat", search: {}, initialPreview: false },
  { label: "a saved starter draft", search: { starter: "1", panel: ["max", "services"] }, initialPreview: false },
  { label: "an explicit preview", search: { preview: "1" }, initialPreview: true },
])("renders the admitted owner's editor for $label", async ({ search, initialPreview }) => {
  const release = "f".repeat(40);
  vi.stubEnv("OMNIA_RELEASE_SHA", release);
  vi.stubEnv("MAX_DEMO_OPENCODE", "1");
  const page = await MaxWorkspacePage({ params, searchParams: Promise.resolve(search) });
  renderToStaticMarkup(page);
  expect(mocks.project).toHaveBeenCalledWith("/api/projects/owned");
  expect(mocks.editor).toHaveBeenCalledTimes(1);
  expect(mocks.editor.mock.calls[0][0]).toEqual({
    project, email: "test@example.invalid", initialPreview, release, openCodeDemo: true,
  });
});

it.each([[MaxPublishPage, "publish"], [MaxIntegrationsPage, "integrations"]] as const)("renders its owner page only after checking access", async (Page, active) => {
  const page = await Page({ params });
  expect(page.props).toMatchObject({ active, projectId: project.id });
  const denied = new Error("Access denied");
  mocks.load.mockRejectedValueOnce(denied);
  await expect(Page({ params })).rejects.toBe(denied);
});
