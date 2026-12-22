import { notFound, redirect } from "next/navigation";

import { getStudioSession } from "../../../../getStudioSession";
import { MaxModuleProjectWorkspace } from "@/components/max/MaxModuleProjectWorkspace";
import { MaxWorkspaceShell } from "@/components/max/MaxWorkspaceShell";
import { MaxOwnerCatalog } from "@/components/max/MaxOwnerCatalog";
import { MaxBookingManagement } from "@/components/max/MaxBookingDesk";
import { MaxPostLaunchDashboard } from "@/components/max/MaxPostLaunchDashboard";
import { MaxOwnerPreviewPage } from "@/components/max/MaxOwnerPreviewPage";
import { MaxProjectConnections } from "@/components/max/MaxProjectConnections";
import { MaxSectionShell } from "@/components/max/MaxSectionShell";
import { MaxLaunchPanel } from "@/components/max/MaxLaunchPanel";
import { MaxProjectSetupDialog } from "@/components/max/MaxProjectSetupDialog";
import { StudioScope } from "@/components/max/StudioProjectLink";
import { StudioProjectActions } from "@/components/max/StudioProjectActions";
import { fetchProject } from "@/lib/max-project-server";
import { moduleDestination } from "@/lib/max-module-navigation";
import { normalizeReleaseSha } from "@/lib/release";
import type { MaxProjectSearch } from "@/lib/max-editor-entry";

export const metadata = { title: "Проект · Yleum Studio", robots: { index: false, follow: false } };

export default async function StudioProject({ params, searchParams }: {
  params: Promise<{ id: string; section?: string[] }>;
  searchParams: Promise<MaxProjectSearch>;
}) {
  const { id, section = [] } = await params;
  if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(id) || section.length > 1) notFound();
  const session = await getStudioSession();
  if (!session) return null;
  const result = await fetchProject(id);
  if (!result.ok) {
    if (result.status === 403 || result.status === 404) redirect("/max/studio");
    if (result.status === 401) redirect("/login?next=/max/studio");
    throw new Error("Не удалось загрузить приложение");
  }
  const project = result.data;
  if (project.template !== "max_miniapp") notFound();
  if (project.source === "studio" && /^studio-[a-f0-9]{16}$/.test(project.slug)) {
    redirect("/max/studio?editor=" + project.slug.slice(7));
  }
  if (project.source === "studio_archived") redirect("/max/studio");
  const query = await searchParams;
  const [area = "editor"] = section;
  const base = "/max/studio/project/" + id;
  const props = { projectId: id, projectName: project.name };
  const wrap = (content: React.ReactNode) => <StudioScope>{content}</StudioScope>;
  if (area === "actions") return wrap(<StudioProjectActions project={project} />);
  if (project.source === "modules") {
    if (section.length) {
      const search = new URLSearchParams();
      for (const [k, v] of Object.entries(query)) if (typeof v === "string") search.set(k, v);
      const target = moduleDestination(id, base + "/" + area + "?" + search);
      redirect(base + target.slice(target.indexOf("?")));
    }
    return wrap(<MaxModuleProjectWorkspace key={id} id={id} email={session.email} />);
  }
  switch (area) {
    case "editor": return wrap(<MaxWorkspaceShell key={id} project={project} email={session.email}
      initialPreview={query.preview === "1"} release={normalizeReleaseSha(process.env.OMNIA_RELEASE_SHA)} />);
    case "preview": return wrap(<MaxOwnerPreviewPage project={project}
      initialDraftRunId={typeof query.attempt === "string" ? query.attempt : undefined} />);
    case "catalog": return wrap(<MaxOwnerCatalog key={id} {...props} />);
    case "manage":
      if (query.section === "catalog") redirect(base + "/catalog");
      return wrap(<MaxBookingManagement key={id} {...props} userKey={session.id} initialTeam={query.section === "team"} />);
    case "dashboard": return wrap(<MaxPostLaunchDashboard {...props} />);
    case "integrations": return wrap(<MaxSectionShell {...props} active="integrations" eyebrow="Настройки"
      title="Подключения" lead="Настройте запуск в MAX и приём оплаты через ЮKassa.">
      <MaxProjectConnections {...props} tab={query.tab === "services" || query.oauth ? "services" : "bot"} />
    </MaxSectionShell>);
    case "settings":
      if (query.tab === "vps") redirect(base + "/publish");
      if (query.tab === "bot") redirect(base + "/integrations");
      return wrap(<MaxSectionShell {...props} active="app" eyebrow="Настройки"
        title="Данные приложения" lead="Описание, владелец и документы">
        <MaxProjectSetupDialog key={id} projectId={id} display="page"
          initialSection={query.section === "owner" || query.section === "policies" ? query.section : "details"} />
      </MaxSectionShell>);
    case "publish": return wrap(<MaxSectionShell {...props} active="publish" eyebrow="Запуск"
      title="Публикация" lead="Проверьте готовность приложения к запуску.">
      <MaxLaunchPanel project={project} standalone />
    </MaxSectionShell>);
    default: notFound();
  }
}
