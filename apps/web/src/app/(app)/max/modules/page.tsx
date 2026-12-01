import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { MaxModuleComposer } from "@/components/max/MaxModuleComposer";
import { getMaxAccessServer, getSession } from "@/lib/auth-mock";

export const metadata: Metadata = {
  title: "Сборка из модулей — Yleum",
  robots: { index: false, follow: false },
};

export default async function MaxModulesPage() {
  const session = await getSession();
  if (!session) redirect("/login?next=%2Fmax%2Fmodules");
  if (session.isAnon) redirect("/max/register");
  if (session.registrationVerificationReason || !(await getMaxAccessServer())?.can_create_project) {
    redirect("/max/onboarding");
  }
  return <MaxModuleComposer key={session.id} email={session.email} ownerKey={session.id} />;
}
