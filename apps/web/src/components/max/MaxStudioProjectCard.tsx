"use client";

import { useRef, useState, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Copy, FileText, MoreVertical, Trash2 } from "lucide-react";
import Link from "next/link";
import { DeleteProjectDialog } from "@/components/projects/DeleteProjectDialog";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { getMaxIntegration } from "@/lib/api/max-integration";
import { getMaxReadiness } from "@/lib/api/max-studio";
import type { Project } from "@/lib/api/types";
import { getMaxJourney } from "@/lib/max-journey";
import { maxProjectStateView } from "@/lib/max-project-state";
import { relativeDateLabel } from "@/lib/relative-date";
import { toast } from "sonner";

const PUBLISHED_FOLLOWUP = {
  app: {
    title: "Опубликовано, остались документы",
    hint: "Подтвердите документы приложения перед следующей публикацией",
  },
  bot: {
    title: "Опубликовано, осталось подключить бота",
    hint: "Подключите бота, чтобы пользователи могли открыть приложение в MAX",
  },
};

/** Полоса пройденного пути: шесть делений вместо мелкой подписи «1 из 6». */
function JourneyProgress({ done, total, draft }: { done: number; total: number; draft?: boolean }) {
  return (
    <span className="max-project-progress" role={draft ? "progressbar" : "img"}
      aria-label={`Пройдено ${done} из ${total} шагов${draft ? "" : " до запуска"}`}
      aria-valuenow={draft ? done : undefined} aria-valuemax={draft ? total : undefined} aria-valuemin={draft ? 0 : undefined}>
      {Array.from({ length: total }, (_, index) => (
        <span key={index} data-done={index < done} />
      ))}
    </span>
  );
}

export function MaxStudioDraftCard({ name, done, total, next, action }: {
  name: string; done: number; total: number; next: string;
  action: { href: string } | { open: () => void };
}) {
  const label = name.trim() || "Без названия";
  const openLabel = `Открыть черновик «${label}»`;
  const open = <>Открыть черновик <ArrowRight className="size-4 shrink-0" aria-hidden="true" /></>;
  return <article className="max-project-row" data-project-draft oai-annotatable={label}>
    <div className="max-project-identity">
      <span className="max-project-monogram" aria-hidden="true"><FileText className="size-5" /></span>
      <div className="min-w-0"><h2>{label}</h2><p>Черновик</p></div>
    </div>
    <div className="max-project-state">
      <strong>Шаг {done + 1} из {total}</strong>
      <JourneyProgress done={done} total={total} draft />
      <small>{next}</small>
    </div>
    <div className="max-project-actions">
      {"href" in action ? <Link className="max-project-next" aria-label={openLabel} data-product-action="open_project" href={action.href}>{open}</Link>
        : <button className="max-project-next" aria-label={openLabel} type="button" onClick={action.open}>{open}</button>}
    </div>
  </article>;
}

function safeProjectPreviewUrl(value: string | null | undefined): string | null {
  const candidate = value?.trim();
  if (!candidate) return null;

  try {
    const url = new URL(candidate, "https://max-studio.invalid");
    if (!(["http:", "https:"] as string[]).includes(url.protocol)) return null;
    if (url.username || url.password) return null;
    return candidate;
  } catch {
    return null;
  }
}

function MaxProjectArtwork({ project }: { project: Project }) {
  const [failed, setFailed] = useState(false);
  const previewUrl = safeProjectPreviewUrl(project.preview_url);

  if (!previewUrl || failed) {
    return (
      <span className="max-project-monogram" aria-hidden="true">
        {Array.from(project.name.trim())[0]?.toUpperCase() || "М"}
      </span>
    );
  }

  return (
    // eslint-disable-next-line @next/next/no-img-element
    <img
      className="max-project-thumbnail"
      src={previewUrl}
      alt={`Превью приложения «${project.name}»`}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}

export function MaxStudioProjectCard({ project, fallbackFocus }: {
  project: Project;
  fallbackFocus?: RefObject<HTMLInputElement | null>;
}) {
  const [deleteOpen, setDeleteOpen] = useState(false);
  const row = useRef<HTMLElement>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const readiness = useQuery({ queryKey: ["max-readiness", project.id], queryFn: () => getMaxReadiness(project.id), retry: false, staleTime: 20_000 });
  const items = readiness.data?.items ?? [];
  const publishedCurrent = readiness.isSuccess && items.some(item => item.id === "publish" && item.done);
  // The card describes the accepted release. A new draft can be ineligible for
  // publication without undoing that release; keep server/wizard readiness intact.
  const cardItems = publishedCurrent ? items.map(item => item.id === "build" ? { ...item, done: true } : item) : items;
  const journey = getMaxJourney(project.id, cardItems);
  const nextStage = readiness.isSuccess ? journey.currentStage : undefined;
  const nextHref = nextStage?.href ?? `/max/${project.id}/dashboard`;
  const status = readiness.isError ? "error" : readiness.isSuccess ? "ready" : "loading";
  const publishedFollowup = publishedCurrent && (nextStage?.id === "app" || nextStage?.id === "bot")
    ? PUBLISHED_FOLLOWUP[nextStage.id] : undefined;
  const state = { ...maxProjectStateView(nextStage, status), ...publishedFollowup };
  // A confirmed public URL remains useful while documents or MAX setup are pending.
  const integration = useQuery({
    queryKey: ["max-integration", project.id],
    queryFn: () => getMaxIntegration(project.id),
    enabled: publishedCurrent,
    retry: false,
    staleTime: 60_000,
  });
  const appUrl = publishedCurrent ? integration.data?.app_url ?? null : null;
  const changed = relativeDateLabel(project.updated_at);

  return (
    <article ref={row} className="max-project-row" oai-annotatable={project.name}>
      <div className="max-project-identity">
        <MaxProjectArtwork key={safeProjectPreviewUrl(project.preview_url) ?? "fallback"} project={project} />
        <div className="min-w-0">
          <h2><Link data-product-action="open_project" href={`/max/${project.id}`} className="max-project-editor-link" aria-label={`Открыть редактор приложения ${project.name}`}>{project.name}</Link></h2>
          {changed && <p>Изменён {changed}</p>}
          {appUrl && (
            <button
              type="button"
              className="max-project-url"
              onClick={() => {
                void navigator.clipboard?.writeText(appUrl)
                  .then(() => toast.success("Адрес скопирован"))
                  .catch(() => toast.error("Не удалось скопировать адрес", { description: "Скопируйте его вручную из раздела «После запуска»." }));
              }}
            >
              {appUrl.replace(/^https?:\/\//, "")}
              <Copy className="size-3 shrink-0" aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
      <div className="max-project-state" data-project-status={state.tone}>
        <strong>{state.title}</strong>
        {status === "ready" && <JourneyProgress done={journey.completedCount} total={journey.total} />}
        <small>{state.hint}</small>
      </div>
      <div className="max-project-actions">
        <Link data-product-action="open_project" href={nextHref} className="max-project-next">{nextStage?.actionLabel ?? (publishedCurrent ? "Статистика" : "Открыть проект")}<ArrowRight className="size-4 shrink-0" /></Link>
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button ref={menuTrigger} type="button" variant="ghost" size="icon" aria-label={`Действия с проектом ${project.name}`} className="size-11 shrink-0"><MoreVertical className="size-4" /></Button></DropdownMenuTrigger>
          <DropdownMenuContent data-max-studio align="end">
            <DropdownMenuItem asChild><Link href={`/max/${project.id}/catalog`}>Товары и услуги</Link></DropdownMenuItem>
            <DropdownMenuItem className="text-danger focus:text-danger" onSelect={() => setDeleteOpen(true)}><Trash2 className="size-4" />Удалить проект</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      </div>
      <DeleteProjectDialog project={project} open={deleteOpen} onOpenChange={setDeleteOpen} maxStudio
        onAccepted={() => {
          if (row.current?.contains(document.activeElement)) fallbackFocus?.current?.focus();
        }}
        onCloseAutoFocus={(event) => {
          const trigger = menuTrigger.current;
          const target = trigger?.isConnected ? trigger : fallbackFocus?.current;
          if (target) {
            event.preventDefault();
            target.focus();
          }
        }} />
    </article>
  );
}
