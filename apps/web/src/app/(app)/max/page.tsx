import type { Metadata } from "next";
import Link from "next/link";
import { redirect } from "next/navigation";

import { MaxStudio } from "@/components/max/MaxStudio";

import { normalizeReleaseSha } from "@/lib/release";
import { getMaxAccessServer, getSession } from "@/lib/auth-mock";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { serverApiFetchResult } from "@/lib/api/server";
import type { Project } from "@/lib/api/types";

export const metadata: Metadata = {
  title: "Yleum — конструктор мини-приложений",
  description:
    "Создайте мини-приложение для мессенджера MAX: мобильный интерфейс, живое превью, production URL и запуск в одном сценарии.",
  robots: { index: false, follow: false },
};

async function guestProjects() {
  const result = await serverApiFetchResult<Project[]>("/api/projects");
  return (
    <main className="min-h-0 flex-1 overflow-y-auto bg-[#f9f8f6] px-5 py-10 text-[#1d222a]">
      <div className="mx-auto max-w-3xl">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <h1 className="text-3xl font-semibold tracking-tight">Мои приложения</h1>
          <Link className="rounded-xl bg-[#0062ee] px-5 py-3 font-medium text-white" href="/#yl-hero-prompt">Создать приложение</Link>
        </div>
        <p className="my-6 text-sm text-[#595f69]">Гостевые проекты доступны в этом браузере, пока сохранена сессия.</p>
        {!result.ok ? <p role="alert">Не удалось загрузить проекты. <Link className="underline" href="/max">Обновить</Link></p>
          : result.data.length === 0 ? <p>У вас пока нет приложений.</p>
            : <ul className="grid gap-3">{result.data.map(project => (
              <li key={project.id}>
                <Link href={`/max/${project.id}`} className="flex items-center justify-between gap-4 rounded-xl border border-[#e5e3df] bg-white p-5 hover:border-[#0062ee]">
                  <span className="min-w-0 break-words font-medium">{project.name}</span>
                  <span className="text-[#005acc]">Открыть</span>
                </Link>
              </li>
            ))}</ul>}
      </div>
    </main>
  );
}

export default async function MaxStudioPage() {
  const session = await getSession();
  if (!session) return null;
  if (session.isAnon) {
    if (isMaxOpenCodeDemo()) return guestProjects();
    redirect("/max/register");
  }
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
