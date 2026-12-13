import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { MaxModuleComposer } from "@/components/max/MaxModuleComposer";
import { getMaxAccessServer, getSession } from "@/lib/auth-mock";
import { presets } from "@/lib/max-composer";
import { validModuleDraftId } from "@/lib/max-module-draft";

export const metadata: Metadata = {
  title: "Сборка из модулей — Yleum",
  robots: { index: false, follow: false },
};

export default async function MaxModulesPage({ searchParams }: { searchParams: Promise<{ preset?: string | string[]; draft?: string | string[] }> }) {
  if (isMaxOpenCodeDemo()) redirect("/max");

  const { preset, draft } = await searchParams;
  const selectedPreset = presets.find(item => item.id === preset)?.id;
  const draftId = validModuleDraftId(draft) ? draft : undefined;
  const session = await getSession();
  const destination = draftId ? `/max/modules?draft=${draftId}` : selectedPreset ? `/max/modules?preset=${selectedPreset}` : "/max/modules";
  if (!session) redirect(`/login?next=${encodeURIComponent(destination)}`);
  if (session.isAnon) redirect("/max/register");
  if (session.registrationVerificationReason || !(await getMaxAccessServer())?.can_create_project) {
    redirect("/max/onboarding");
  }
  return <MaxModuleComposer key={`${session.id}:${draftId ?? selectedPreset ?? "new"}`} email={session.email}
    ownerKey={session.id} presetId={selectedPreset} initialDraftId={draftId} />;
}
