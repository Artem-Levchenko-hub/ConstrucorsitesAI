import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { MaxStudio } from "@/components/max/MaxStudio";

import { normalizeReleaseSha } from "@/lib/release";
import { getMaxAccessServer, getSession } from "@/lib/auth-mock";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";

export const metadata: Metadata = {
  title: "Yleum — конструктор мини-приложений",
  description:
    "Создайте мини-приложение для мессенджера MAX: мобильный интерфейс, живое превью, production URL и запуск в одном сценарии.",
  robots: { index: false, follow: false },
};

export default async function MaxStudioPage() {
  const session = await getSession();
  if (!session) return null;
  if (session.isAnon) redirect("/max/register");
  if (session.registrationVerificationReason) redirect("/max/onboarding");
  const access = await getMaxAccessServer();
  if (!access?.can_create_project) redirect("/max/onboarding");

  return (
    <MaxStudio
      email={session.email}
      ownerKey={session.id}
      release={normalizeReleaseSha(process.env.OMNIA_RELEASE_SHA)}
      openCodeDemo={isMaxOpenCodeDemo()}
    />
  );
}
