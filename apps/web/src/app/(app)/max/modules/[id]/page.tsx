import type { Metadata } from "next";
import { redirect } from "next/navigation";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { MaxModuleProjectWorkspace } from "@/components/max/MaxModuleProjectWorkspace";
import { getSession } from "@/lib/auth-mock";

export const metadata: Metadata = {
  title: "Модульное приложение — Yleum",
  robots: { index: false, follow: false },
};

export default async function MaxModuleProjectPage({ params }: { params: Promise<{ id: string }> }) {
  if (isMaxOpenCodeDemo()) redirect("/max");

  const { id } = await params;
  const session = await getSession();
  if (!session) redirect(`/login?next=${encodeURIComponent(`/max/modules/${id}`)}`);
  if (session.isAnon) redirect("/max/register");
  return <MaxModuleProjectWorkspace id={id} email={session.email} />;
}
