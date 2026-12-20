import type { Metadata } from "next";

import { MaxStudioHeader } from "@/components/max/MaxStudioHeader";
import { StudioWorkspace } from "@/components/max/StudioWorkspace";
import { getStudioSession } from "../getStudioSession";

export const metadata: Metadata = {
  title: "Новый конструктор — Yleum",
  robots: { index: false, follow: false },
};

export default async function StudioPage() {
  const session = await getStudioSession();
  if (!session) return null;

  return (
    <div data-max-studio className="max-studio-workspace">
      <MaxStudioHeader email={session.email} showLearning={false} constructorPage="studio" />
      <StudioWorkspace />
    </div>
  );
}
