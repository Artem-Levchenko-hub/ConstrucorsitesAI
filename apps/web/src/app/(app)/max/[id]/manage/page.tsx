import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { MaxBookingManagement } from "@/components/max/MaxBookingDesk";
import { getSession } from "@/lib/auth-mock";
import { loadMaxProject } from "@/lib/max-project-server";

export const metadata: Metadata = { title: "Управление — Yleum", robots: { index: false, follow: false } };

export default async function MaxManagePage({ params, searchParams }: {
  params: Promise<{ id: string }>;
  searchParams?: Promise<{ section?: string | string[] }>;
}) {
  const { id } = await params;
  const section = (await searchParams)?.section;
  const legacyCatalog = section === "catalog";
  const initialTeam = section === "team";
  const nextPath = `/max/${id}/manage${legacyCatalog ? "?section=catalog" : initialTeam ? "?section=team" : ""}`;
  const project = await loadMaxProject(id, nextPath);
  if (legacyCatalog) redirect(`/max/${encodeURIComponent(project.id)}/catalog`);
  const session = await getSession();
  if (!session) redirect(`/login?next=${encodeURIComponent(nextPath)}`);
  return <MaxBookingManagement key={`${session.id}:${project.id}`} userKey={session.id}
    projectId={project.id} projectName={project.name} initialTeam={initialTeam} />;
}
