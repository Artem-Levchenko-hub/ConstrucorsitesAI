"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { skipToken, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";
import { designAllowanceQuery, notifyDesignAllowance, watchDesignAllowance } from "@/lib/api/design-allowance";
import { describeApiError } from "@/lib/api/errors";
import { getModuleDesignProgress, type InterfaceChat, type ModuleDesignStage } from "@/lib/api/max-module-projects";
import styles from "./max-module-composer.module.css";

type Request = { id: string; brief: string; delivered: boolean; ideas?: true; chat?: InterfaceChat };
type Delivery = { intent: Request; replay: boolean; ready?: boolean; resultJson?: string | null };
export const progressKey = (projectId: string, id?: string) => ["max-design-progress", projectId, id] as const;

export const workingStageText: Partial<Record<ModuleDesignStage, string>> = {
  accepted: "Сервер принял запрос.",
  generating: "Модель изучает пожелания и готовит дизайн…",
  checking: "Проверяем, можно ли применить предложенный дизайн…",
  rendering: "Открываем экраны в браузере на ширине 320 и 390 пикселей…",
  reviewing: "Дизайнер смотрит снимки экранов и оценивает результат…",
  rechecking: "Повторно проверяем доработанную вёрстку в браузере…",
  images: "Создаём изображения для выбранных экранов…",
  retrying: "Уточняем запрос. Модель готовит исправленный вариант…",
};

export function DesignPrompt({ label, value, onChange, maxLength, disabled, placeholder }: {
  label: string; value: string; onChange: (value: string) => void;
  maxLength: number; disabled?: boolean; placeholder: string;
}) {
  return <label>{label}
    <span className={styles.designPrompt} data-value={value}>
      <textarea rows={2} value={value} maxLength={maxLength} disabled={disabled}
        placeholder={placeholder} onChange={event => onChange(event.target.value)} />
    </span>
  </label>;
}

export function readRequest(key: string): Request | null {
  try {
    const request = JSON.parse(sessionStorage.getItem(key) ?? "null");
    return request && typeof request.id === "string" && typeof request.brief === "string" &&
      typeof request.delivered === "boolean" && (request.ideas === undefined || request.ideas === true) ? request : null;
  } catch { return null; }
}

function writeRequest(key: string, value: Request | null) {
  try {
    if (value) sessionStorage.setItem(key, JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch { /* The same intent remains available in this tab's memory. */ }
}

function outcomeUnknown(error: unknown) {
  return !(error instanceof ApiError) || !error.status || error.status >= 500 ||
    error.code === "design_request_in_progress";
}

export function useDesignSuggestion<T>(
  scope: string, projectId: string,
  send: (text: string, requestId: string, ideas?: true, chat?: InterfaceChat) => Promise<T>,
  onResult: (value: T, requestId: string, brief: string, replay: boolean, chat?: InterfaceChat) => void,
  { confirmProgress = false }: { confirmProgress?: boolean } = {},
) {
  const key = `yleum:design-request:${scope}`;
  const [delivered, setDelivered] = useState(() => readRequest(key));
  const [pendingIntent, setPendingIntent] = useState(() => readRequest(key + ":pending"));
  const running = useRef(false);
  const recoveredId = useRef<string>(null);
  const lastIdeas = useRef<{ id: string; value: T }>(null);
  const queryClient = useQueryClient();
  const allowance = useQuery({ ...designAllowanceQuery, refetchOnWindowFocus: "always",
    refetchInterval: q => q.state.data?.reserved ? 15_000 : false });
  const { refetch } = allowance;
  useEffect(() => watchDesignAllowance(() => {
    // An initial read started before the other tab's edit can still be in flight.
    void queryClient.cancelQueries({ queryKey: designAllowanceQuery.queryKey })
      .then(() => refetch());
  }), [queryClient, refetch]);
  const resetsAt = allowance.data?.resets_at;
  useEffect(() => {
    if (!resetsAt) return;
    const resetTime = Date.parse(resetsAt);
    const wait = resetTime - Date.now();
    if (wait < 0 || !Number.isFinite(wait)) return;
    // A subscription month can outlast the browser's maximum timer delay.
    let timer: ReturnType<typeof setTimeout>;
    function schedule(delay: number) {
      const step = Math.min(delay, 2_000_000_000);
      timer = setTimeout(() => {
        if (delay > step) schedule(Math.max(0, resetTime - Date.now()));
        else void refetch();
      }, step + 1);
    }
    schedule(wait);
    return () => clearTimeout(timer);
  }, [refetch, resetsAt]);
  function rememberPending(intent: Request | null) {
    setPendingIntent(intent);
    writeRequest(key + ":pending", intent);
  }
  const request = useMutation({
    mutationKey: ["design-suggestion", scope],
    mutationFn: async ({ intent, resultJson, ready }: Delivery): Promise<T> => {
      const reopening = intent.delivered || (intent.ideas && ready);
      const saved = resultJson ?? (reopening
        ? (await getModuleDesignProgress(projectId, intent.id)).result_json : null);
      if (saved != null) return JSON.parse(saved) as T;
      if (intent.ideas && reopening) throw new Error("Не удалось открыть сохранённые идеи. Попробуйте открыть их ещё раз.");
      if (intent.chat) return send(intent.brief, intent.id, intent.ideas, intent.chat);
      return intent.ideas ? send(intent.brief, intent.id, true) : send(intent.brief, intent.id);
    },
    onSuccess: (value, { intent, replay }) => {
      const saved = { ...intent, delivered: true };
      lastIdeas.current = intent.ideas ? { id: intent.id, value } : null;
      setDelivered(saved);
      writeRequest(key, saved);
      rememberPending(null);
      onResult(value, intent.id, intent.brief, replay, intent.chat);
    },
    onError: async (error, { intent, replay, ready }) => {
      if (!outcomeUnknown(error)) {
        if (!replay) rememberPending(null);
      } else if (confirmProgress && !ready && !intent.delivered) {
        // An earlier null status can predate the submission. Check again before unlocking.
        const queryKey = progressKey(projectId, intent.id);
        await queryClient.cancelQueries({ queryKey, exact: true });
        await queryClient.fetchQuery({ queryKey, retry: false, staleTime: 0,
          queryFn: ({ signal }) => getModuleDesignProgress(projectId, intent.id, signal),
        }).catch(() => undefined);
      }
    },
    onSettled: async () => {
      notifyDesignAllowance();
      try { await allowance.refetch(); } finally { running.current = false; }
    },
    retry: false,
  });
  const activeId = pendingIntent?.id;
  const progress = useQuery({
    queryKey: progressKey(projectId, activeId),
    queryFn: activeId ? ({ signal }) => getModuleDesignProgress(projectId, activeId, signal) : skipToken,
    retry: false,
    gcTime: 0,
    refetchOnReconnect: "always",
    refetchInterval(query) {
      const stage = query.state.data?.stage;
      const unresolved = stage == null && query.state.dataUpdateCount + query.state.errorUpdateCount < 4;
      return unresolved || (request.isPending && stage !== "ready") || (stage && workingStageText[stage])
        ? 2500 : false;
    },
  });
  const stage = progress.data?.stage;
  const working = stage && workingStageText[stage];
  const statusUnknown = Boolean(confirmProgress && pendingIntent && (stage === undefined || progress.isError));
  const canStart = !statusUnknown && allowance.isSuccess && (allowance.data.unlimited === true || allowance.data.remaining > 0) &&
    (!pendingIntent || stage === null || stage === "ended");
  const resultJson = progress.data?.result_json;
  const { mutate, isPending } = request;
  useEffect(() => {
    if (stage !== "ready" || !pendingIntent || statusUnknown || isPending || running.current ||
      recoveredId.current === pendingIntent.id) return;
    // The durable ready status means this ID already has a stored result.
    recoveredId.current = pendingIntent.id;
    running.current = true;
    mutate({ intent: pendingIntent, replay: true, ready: true, resultJson });
  }, [stage, pendingIntent, statusUnknown, isPending, mutate, resultJson]);
  const activity = working ||
    (request.isPending ? (request.variables?.intent.delivered || stage === "ready" ? "Открываем сохранённое предложение…" :
      "Отправляем пожелания к дизайну…") :
      stage === "ready" ? "Предложение сохранено. Его можно открыть повторно." : undefined);
  const previous = pendingIntent ?? delivered;
  function submit(brief: string, replay: boolean, ideas?: true, chat?: InterfaceChat) {
    if (running.current || isPending || working || statusUnknown || (!replay && (!canStart || brief.trim().length < 3))) return;
    const intent = replay ? previous : { brief: brief.trim(), id: crypto.randomUUID(), delivered: false, ideas, chat };
    if (!intent) return;
    const cached = lastIdeas.current;
    if (replay && intent.id === cached?.id) {
      request.reset();
      onResult(cached.value, intent.id, intent.brief, true, intent.chat);
      return;
    }
    running.current = true;
    if (!intent.delivered) rememberPending(intent);
    const activeReplay = replay && intent.id === activeId;
    request.mutate({ intent, replay, ready: activeReplay && stage === "ready", resultJson: activeReplay ? resultJson : undefined });
  }
  return { allowance, canStart, previous, submit, pending: isPending || Boolean(working), error: request.error, activity, stage,
    statusUnknown, checkingStatus: progress.isFetching, refreshProgress: progress.refetch };
}

const resetDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long" });

export type Editor = ReturnType<typeof useDesignSuggestion>;

export function DesignAllowanceStatus({ editor, id, supportsIdeas }: { editor: Editor; id?: string; supportsIdeas?: boolean }) {
  const { allowance } = editor;
  const data = allowance.isSuccess ? allowance.data : undefined;
  const reset = data?.resets_at ? Date.parse(data.resets_at) : NaN;
  const inProgress = data && data.reserved > 0 ? `В обработке — ${data.reserved}.` : "";
  return <div id={id} role="status">
    {data?.unlimited ? <>
      <strong>ИИ-правки без ограничений</strong>
      <p>Доступно на тестовом аккаунте.{inProgress && ` ${inProgress}`}</p>
    </> : data ? <>
      <strong>ИИ-правок доступно {data.remaining} из {data.limit}</strong>
      <p>{data.limit === 0 ? "Сейчас тариф не даёт новых ИИ-правок." : data.period === "lifetime" ? "Пробный запас на весь аккаунт." :
        `Общий запас для всех проектов${Number.isFinite(reset) ? ` до ${resetDate.format(reset)}` : ""}.`}
        {" "}{inProgress || (data.remaining > 0 ?
          supportsIdeas ? "Запрос идей или одного варианта расходует одну ИИ-правку."
            : "Один готовый вариант расходует одну правку." : "Готовые варианты можно применять.")}
        {data.remaining === 0 && !data.reserved && <> <Link href="/billing/plan" className={styles.inlineLink}>Условия тарифа</Link></>}
      </p>
    </> : allowance.isError ? <p>Не удалось загрузить остаток ИИ-правок. Ручные изменения доступны.</p>
      : <p>Проверяем остаток ИИ-правок…</p>}
  </div>;
}

export function designActions(editor: Editor, brief: string, busy: boolean, ideasBrief?: string, chat?: InterfaceChat) {
  const { previous } = editor;
  const uncertain = previous && !previous.delivered && JSON.stringify(previous.chat) === JSON.stringify(chat);
  const pending = busy || editor.pending || editor.statusUnknown;
  const text = brief.trim();
  // An ambiguous retry uses the original intent even when the last unit is held.
  const retrySame = Boolean(uncertain && !previous.ideas && text === previous.brief);
  const retryIdeas = Boolean(uncertain && previous.ideas && ideasBrief === previous.brief);
  return { pending, text, retrySame, retryIdeas,
    canSend: !pending && text.length >= 3 && (editor.canStart || retrySame),
    canAskIdeas: !pending && !!ideasBrief && ideasBrief.length >= 3 && (editor.canStart || retryIdeas),
    reopenLabel: previous && !retrySame && !retryIdeas
      ? previous.delivered ? previous.ideas ? "Открыть последние идеи" : "Открыть последнее предложение"
        : previous.ideas ? "Повторить запрос идей" : "Повторить предыдущий запрос"
      : undefined,
  };
}

export function MaxDesignSuggestion({ editor, brief, busy, label, ideasBrief, showPrevious = true }: {
  editor: Editor; brief: string; busy: boolean; label: string; ideasBrief?: string; showPrevious?: boolean;
}) {
  const hint = useId();
  const { allowance, previous } = editor;
  const { text, pending, retrySame, retryIdeas, canSend, canAskIdeas, reopenLabel } =
    designActions(editor, brief, busy, ideasBrief);
  return <div className={styles.designAllowance}>
    <DesignAllowanceStatus editor={editor} id={hint} supportsIdeas={ideasBrief !== undefined} />
    {editor.activity && <p className={styles.designProgress} role="status">{editor.activity}</p>}
    {editor.statusUnknown && !editor.pending && <p className={styles.designProgress} role="status">
      {editor.checkingStatus ? "Проверяем состояние запроса…" : "Не удалось подтвердить состояние запроса."}
    </p>}
    <div className={styles.projectActions}>
      <Button type="button" aria-describedby={hint}
        variant={ideasBrief && text.length < 3 ? "outline" : "primary"}
        disabled={!canSend}
        data-product-action="edit_design" onClick={() => editor.submit(text, retrySame)}>
        {editor.pending && ideasBrief === undefined ? "Готовим предложение…" : retrySame ? "Повторить запрос" :
          previous?.delivered && !previous.ideas && previous.brief === text ? "Предложить другой вариант" : label}
      </Button>
      {ideasBrief !== undefined && <Button type="button" aria-describedby={hint}
        variant={text.length >= 3 ? "outline" : "primary"}
        disabled={!canAskIdeas}
        data-product-action="edit_design" onClick={() => editor.submit(ideasBrief, retryIdeas, true)}>
        {retryIdeas ? "Повторить запрос идей" : "Предложить 2 идеи"}
      </Button>}
      {previous && reopenLabel && (!previous.delivered || showPrevious) &&
        <Button type="button" variant="outline" disabled={pending} onClick={() => editor.submit(previous.brief, true)}>
          {reopenLabel}
        </Button>}
      {editor.statusUnknown && !editor.checkingStatus && !editor.pending && <Button type="button" variant="outline"
        onClick={() => void editor.refreshProgress()}>Проверить состояние запроса</Button>}
      {allowance.isError && <Button type="button" variant="outline" disabled={allowance.isFetching}
        onClick={() => void allowance.refetch()}>Проверить остаток</Button>}
    </div>
    {editor.error && <p role="alert">{describeApiError(editor.error)}</p>}
  </div>;
}
