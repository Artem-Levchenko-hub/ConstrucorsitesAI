"use client";

import { useRef, useState, type RefObject } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Copy, FileText, MoreVertical, Trash2 } from "lucide-react";
import Link from "./StudioProjectLink";
import { DeleteProjectDialog } from "@/components/projects/DeleteProjectDialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { getMaxIntegration } from "@/lib/api/max-integration";
import { getMaxReadiness } from "@/lib/api/max-studio";
import type { Project } from "@/lib/api/types";
import { getMaxJourney } from "@/lib/max-journey";
import type { ModuleDraftDeletionResult } from "@/lib/max-module-draft";
import { moduleDestination, moduleLink } from "@/lib/max-module-navigation";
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

function DeleteModuleDraftButton({ label, step, remove, fallbackFocus }: {
  label: string; step: string; remove: () => ModuleDraftDeletionResult;
  fallbackFocus: RefObject<HTMLInputElement | null>;
}) {
  const trigger = useRef<HTMLButtonElement>(null);
  const [confirmation, setConfirmation] = useState<{ label: string; step: string; remove: typeof remove } | null>(null);
  const [failure, setFailure] = useState<Exclude<ModuleDraftDeletionResult, "deleted"> | null>(null);

  function changeOpen(open: boolean) {
    setFailure(null);
    setConfirmation(open ? { label, step, remove } : null);
  }

  function confirm() {
    if (!confirmation) return;
    const result = confirmation.remove();
    if (result === "deleted") {
      changeOpen(false);
      toast.success("Черновик удалён");
    } else setFailure(result);
  }

  return <Dialog open={confirmation !== null} onOpenChange={changeOpen}>
    <DialogTrigger asChild><Button ref={trigger} type="button" variant="ghost" size="icon" className="size-11 shrink-0"
      aria-label={`Удалить черновик «${label}»`} title="Удалить черновик"><Trash2 aria-hidden="true" /></Button></DialogTrigger>
    <DialogContent data-max-studio onCloseAutoFocus={event => {
      if (!trigger.current?.isConnected && fallbackFocus.current) {
        event.preventDefault();
        fallbackFocus.current.focus();
      }
    }}>
      <DialogHeader className="pr-8">
        <DialogTitle>Удалить черновик?</DialogTitle>
        <DialogDescription className="break-words">
          Черновик «{confirmation?.label ?? label}», шаг {confirmation?.step ?? step}, будет удалён из этого браузера.
        </DialogDescription>
      </DialogHeader>
      {failure && <p role="alert" className="text-sm text-danger-fg">{failure === "changed"
        ? "Черновик изменился. Закройте окно и откройте его снова, чтобы подтвердить удаление актуальной версии."
        : "Не удалось удалить черновик из этого браузера. Попробуйте ещё раз."}</p>}
      <DialogFooter>
        <Button type="button" variant="ghost" size="lg" onClick={() => changeOpen(false)} autoFocus>Отмена</Button>
        <Button type="button" variant="danger" size="lg" onClick={confirm} disabled={failure === "changed"}>Удалить черновик</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>;
}

export function MaxStudioDraftCard({ label, done, total, next, action, fallbackFocus }: {
  label: string; done: number; total: number; next: string;
  action: { href: string; remove: () => ModuleDraftDeletionResult } | { open: () => void };
  fallbackFocus: RefObject<HTMLInputElement | null>;
}) {
  const step = `${done + 1} из ${total}`;
  const openLabel = `Открыть черновик «${label}»`;
  const open = <>Открыть черновик <ArrowRight className="size-4 shrink-0" aria-hidden="true" /></>;
  return <article className="max-project-row" data-project-draft oai-annotatable={label}>
    <div className="max-project-identity">
      <span className="max-project-monogram" aria-hidden="true"><FileText className="size-5" /></span>
      <div className="min-w-0"><h2>{label}</h2><p>Черновик</p></div>
    </div>
    <div className="max-project-state">
      <strong>Шаг {step}</strong>
      <JourneyProgress done={done} total={total} draft />
      <small>{next}</small>
    </div>
    <div className="max-project-actions">
      {"href" in action ? <><Link className="max-project-next" aria-label={openLabel} data-product-action="open_project" href={action.href}>{open}</Link>
        <DeleteModuleDraftButton label={label} step={step} remove={action.remove} fallbackFocus={fallbackFocus} /></>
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

type CardProps = { project: Project; fallbackFocus?: RefObject<HTMLInputElement | null> };

export function MaxStudioProjectCard(props: CardProps) {
  const { project } = props;
  if (project.source !== "studio") return <NativeProjectCard {...props} />;

  const href = "/max/studio?editor=" + encodeURIComponent(project.slug.replace(/^studio-/, ""));
  const changed = relativeDateLabel(project.updated_at);
  return (
    <article className="max-project-row" oai-annotatable={project.name}>
      <div className="max-project-identity">
        <MaxProjectArtwork project={project} />
        <div className="min-w-0">
          <h2><Link data-product-action="open_project" href={href} className="max-project-editor-link">{project.name}</Link></h2>
          {changed && <p>Изменён {changed}</p>}
        </div>
      </div>
      <div className="max-project-state">Новый конструктор</div>
      <div className="max-project-actions">
        <Link data-product-action="open_project" href={href} className="max-project-next">
          Открыть <ArrowRight className="size-4 shrink-0" />
        </Link>
      </div>
    </article>
  );
}

function NativeProjectCard({ project, fallbackFocus }: CardProps) {
  const [deleteOpen, setDeleteOpen] = useState(false);
  const row = useRef<HTMLElement>(null);
  const menuTrigger = useRef<HTMLButtonElement>(null);
  const modular = project.source === "modules";
  const editorHref = modular ? moduleLink(project.id, "app") : `/max/${project.id}`;
  const readiness = useQuery({ queryKey: ["max-readiness", project.id], queryFn: () => getMaxReadiness(project.id), retry: false, staleTime: 20_000 });
  const items = readiness.data?.items ?? [];
  const publishedCurrent = readiness.isSuccess && items.some(item => item.id === "publish" && item.done);
  // The card describes the accepted release. A new draft can be ineligible for
  // publication without undoing that release; keep server/wizard readiness intact.
  const cardItems = publishedCurrent ? items.map(item => item.id === "build" ? { ...item, done: true } : item) : items;
  const journey = getMaxJourney(project.id, cardItems);
  const nextStage = readiness.isSuccess ? journey.currentStage : undefined;
  const moduleBuild = modular && nextStage?.id === "build";
  const destination = (path: string) => modular ? moduleDestination(project.id, path) : path;
  const nextHref = modular && !readiness.isSuccess ? editorHref
    : destination(nextStage?.href ?? `/max/${project.id}/dashboard`);
  const actionLabel = moduleBuild ? "Посмотреть сборку"
    : nextStage?.actionLabel ?? (publishedCurrent ? "Статистика" : "Открыть проект");
  const status = readiness.isError ? "error" : readiness.isSuccess ? "ready" : "loading";
  const publishedFollowup = publishedCurrent && (nextStage?.id === "app" || nextStage?.id === "bot")
    ? PUBLISHED_FOLLOWUP[nextStage.id] : undefined;
  const state = moduleBuild
    ? { tone: "build", title: "Проверьте сборку модулей", hint: "Откройте проект, чтобы увидеть ход установки или продолжить её" }
    : { ...maxProjectStateView(nextStage, status), ...publishedFollowup };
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
          <h2><Link data-product-action="open_project" href={editorHref} className="max-project-editor-link" aria-label={`Открыть редактор приложения ${project.name}`}>{project.name}</Link></h2>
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
        <Link data-product-action="open_project" href={nextHref} className="max-project-next">{actionLabel}<ArrowRight className="size-4 shrink-0" /></Link>
        <DropdownMenu>
          <DropdownMenuTrigger asChild><Button ref={menuTrigger} type="button" variant="ghost" size="icon" aria-label={`Действия с проектом ${project.name}`} className="size-11 shrink-0"><MoreVertical className="size-4" /></Button></DropdownMenuTrigger>
          <DropdownMenuContent data-max-studio align="end">
            <DropdownMenuItem asChild><Link href={destination(`/max/${project.id}/catalog`)}>Товары и услуги</Link></DropdownMenuItem>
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
