"use client";

import { moduleLink } from "@/lib/max-module-navigation";
import { Bot, Plug } from "lucide-react";
import Link, { useProjectHref } from "./StudioProjectLink";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { FigmaIntegrationHub } from "./FigmaIntegrationHub";
import { MaxConnectionWizard } from "./MaxConnectionWizard";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import "./max-connection-wizard.css";

export function MaxProjectConnections({ projectId, projectName, tab, modular = false }: {
  modular?: boolean;
  projectId: string;
  projectName: string;
  tab: "bot" | "services";
}) {
  const route = useProjectHref();
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const projectHref = `/max/${projectId}`;
  const connectionsHref = `${projectHref}/integrations`;
  const isBotTab = tab === "bot";
  useMaxWorkspaceDraftGuard(false, busy);

  return (
    <div className={`max-project-connections${isBotTab ? " max-project-connections--bot" : ""}`}>
      {!modular && <nav className="max-connections-nav" aria-label="Тип подключения">
        <Link href={connectionsHref} aria-current={isBotTab ? "page" : undefined}><Bot aria-hidden="true" />Бот MAX</Link>
        <Link href={`${connectionsHref}?tab=services`} aria-current={!isBotTab ? "page" : undefined}><Plug aria-hidden="true" />Сервисы</Link>
      </nav>}
      {isBotTab
        ? <MaxConnectionWizard modular={modular} key={projectId} projectId={projectId} onBusyChange={setBusy}
            onNavigate={() => router.push(route(modular ? moduleLink(projectId, "publish") : `${projectHref}/publish`))} />
        : <FigmaIntegrationHub key={projectId} projectId={projectId} projectName={projectName}
            modular={modular} embedded onBusyChange={setBusy} onExit={() => router.push(route(modular ? moduleLink(projectId, "app") : projectHref))} />}
    </div>
  );
}
