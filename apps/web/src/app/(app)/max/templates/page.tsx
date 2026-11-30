import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { MaxTemplateGallery } from "@/components/max/MaxTemplateGallery";
import { getMaxAccessServer, getSession } from "@/lib/auth-mock";

export const metadata: Metadata = { title: "Шаблонные генерации — Yleum", robots: { index: false, follow: false } };

export default async function MaxTemplatesPage() {
  const session = await getSession();
  if (!session) redirect("/login?next=%2Fmax%2Ftemplates");
  if (session.isAnon) redirect("/max/register");
  if (session.registrationVerificationReason || !(await getMaxAccessServer())?.can_create_project) {
    redirect("/max/onboarding");
  }
  return <MaxTemplateGallery key={session.id} email={session.email} ownerKey={session.id} />;
}
