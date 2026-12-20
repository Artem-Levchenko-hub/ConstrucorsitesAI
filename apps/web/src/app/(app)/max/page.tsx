import type { Metadata } from "next";

import { MaxStudio } from "@/components/max/MaxStudio";

import { normalizeReleaseSha } from "@/lib/release";
import { getStudioSession } from "./getStudioSession";

export const metadata: Metadata = {
  title: "Yleum — конструктор мини-приложений",
  description:
    "Создайте мини-приложение для мессенджера MAX: мобильный интерфейс, живое превью, production URL и запуск в одном сценарии.",
  robots: { index: false, follow: false },
};

export default async function MaxStudioPage() {
  const session = await getStudioSession();
  if (!session) return null;

  return <MaxStudio email={session.email} ownerKey={session.id} release={normalizeReleaseSha(process.env.OMNIA_RELEASE_SHA)} />;
}
