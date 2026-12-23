import type { Metadata } from "next";

import { StudioWorkspace } from "@/components/max/StudioWorkspace";
import { getStudioSession } from "../getStudioSession";

export const metadata: Metadata = {
  title: "Новый конструктор — Yleum",
  robots: { index: false, follow: false },
};

export default async function StudioPage({ searchParams }: {
  searchParams: Promise<{ editor?: string }>;
}) {
  const { editor } = await searchParams;
  const session = await getStudioSession();
  if (!session) return null;

  return (
    <div data-max-studio className="max-studio-workspace">
      <StudioWorkspace email={session.email} editor={typeof editor === "string" && /^[0-9a-f]{16}$/.test(editor) ? editor : undefined} />
    </div>
  );
}
