import { ProductMetricsScreen } from "@/components/marketing/ProductMetrics";
import type { Metadata } from "next";
import { notFound, redirect } from "next/navigation";

import { MaxWorkspaceShell } from "@/components/max/MaxWorkspaceShell";

import { normalizeReleaseSha } from "@/lib/release";
import { getSession } from "@/lib/auth-mock";
import { mockApi, USE_MOCKS } from "@/lib/api/mocks";
import { serverApiFetchResult, type ServerFetchResult } from "@/lib/api/server";
import type { Project } from "@/lib/api/types";
import { legacyMaxEditorDestination, type MaxProjectSearch } from "@/lib/max-editor-entry";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";

export const metadata: Metadata = {
  title: "Редактор MAX Mini App",
  robots: { index: false, follow: false },
};

async function loadProject(id: string): Promise<ServerFetchResult<Project>> {
  if (USE_MOCKS) {
    try {
      return { ok: true, data: await mockApi.getProject(id) };
    } catch {
      return { ok: false, status: 404 };
    }
  }
  return serverApiFetchResult<Project>(`/api/projects/${id}`);
}

export default async function MaxWorkspacePage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams?: Promise<MaxProjectSearch>;
}) {
  const { id } = await params;
  const session = await getSession();
  if (!session) return null;

  const result = await loadProject(id);
  if (!result.ok) {
    if (result.status === 401) redirect(`/login?next=/max/${id}`);
    if (result.status === 403 || result.status === 404) redirect("/max");
    notFound();
  }
  const project = result.data;
  const openCodeDemo = isMaxOpenCodeDemo();
  // Only MAX Mini Apps have an editor here; anything else goes back to the cabinet.
  if (project.template !== "max_miniapp") redirect("/max");
  if (project.source === "modules") {
    redirect(openCodeDemo ? "/max" : `/max/modules/${encodeURIComponent(project.id)}`);
  }
  const query = (await searchParams) ?? {};
  const destination = legacyMaxEditorDestination(project.id, query);
  if (destination) redirect(destination);

  return (
    <>
      <ProductMetricsScreen route="project" />
      <MaxWorkspaceShell
        initialPreview={query.preview === "1"}
        openCodeDemo={openCodeDemo}
        guest={openCodeDemo && session.isAnon}
        project={project}
        email={session.email}
        release={normalizeReleaseSha(process.env.OMNIA_RELEASE_SHA)}
      />
    </>
  );
}
