import type { Metadata } from "next";

import { StudioWorkspace } from "@/components/max/StudioWorkspace";
import { getStudioSession } from "./getStudioSession";

export const metadata: Metadata = {
  title: "Мои приложения — Yleum",
  robots: { index: false, follow: false },
};

export default async function StudioPage({ searchParams }: {
  searchParams: Promise<{ editor?: string; yookassa?: string }>;
}) {
  const { editor, yookassa } = await searchParams;
  const session = await getStudioSession();
  if (!session) return null;
  const project = typeof editor === "string" && /^[0-9a-f]{16}$/.test(editor) ? editor : undefined;
  const attempt = project && typeof yookassa === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/.test(yookassa)
    ? yookassa : undefined;

  return (
    <div data-max-studio className="max-studio-workspace">
      <StudioWorkspace email={session.email} editor={project} yookassa={attempt} />
    </div>
  );
}
