"use client";

import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";
import { skipToken, useMutation, useQuery } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api/client";
import { designAllowanceQuery } from "@/lib/api/design-allowance";
import { describeApiError } from "@/lib/api/errors";
import { getModuleDesignProgress, type ModuleDesignStage } from "@/lib/api/max-module-projects";
import styles from "./max-module-composer.module.css";

type Request = { id: string; brief: string; delivered: boolean };
type Delivery = { intent: Request; replay: boolean; resultJson?: string | null };

const workingStageText: Partial<Record<ModuleDesignStage, string>> = {
  accepted: "Сервер принял запрос.",
  generating: "Модель изучает пожелания и готовит дизайн…",
  checking: "Проверяем, можно ли применить предложенный дизайн…",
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

function readRequest(key: string): Request | null {
  try {
    const request = JSON.parse(sessionStorage.getItem(key) ?? "null");
    return request && typeof request.id === "string" && typeof request.brief === "string" &&
      typeof request.delivered === "boolean" ? request : null;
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
  send: (text: string, requestId: string) => Promise<T>, onResult: (value: T) => void,
) {
  const key = `yleum:design-request:${scope}`;
  const [delivered, setDelivered] = useState(() => readRequest(key));
  const [pendingIntent, setPendingIntent] = useState(() => readRequest(key + ":pending"));
  const running = useRef(false);
  const recoveredId = useRef<string>(null);
  const allowance = useQuery({ ...designAllowanceQuery, refetchOnWindowFocus: "always",
    refetchInterval: q => q.state.data?.reserved ? 15_000 : false });
  const { refetch } = allowance;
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
    mutationFn: async ({ intent, resultJson }: Delivery): Promise<T> => {
      const saved = resultJson ?? (intent.delivered
        ? (await getModuleDesignProgress(projectId, intent.id)).result_json : null);
      return saved == null ? send(intent.brief, intent.id) : JSON.parse(saved) as T;
    },
    onSuccess: (value, { intent }) => {
      const saved = { ...intent, delivered: true };
      setDelivered(saved);
      writeRequest(key, saved);
      rememberPending(null);
      onResult(value);
    },
    onError: (error, { replay }) => {
      if (!replay && !outcomeUnknown(error)) rememberPending(null);
    },
    onSettled: async () => {
      try { await allowance.refetch(); } finally { running.current = false; }
    },
    retry: false,
  });
  const activeId = pendingIntent?.id;
  const progress = useQuery({
    queryKey: ["max-design-progress", projectId, activeId],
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
  const canStart = allowance.isSuccess && (allowance.data.unlimited === true || allowance.data.remaining > 0) &&
    (!pendingIntent || stage === null || stage === "ended");
  const resultJson = progress.data?.result_json;
  const { mutate, isPending } = request;
  useEffect(() => {
    if (stage !== "ready" || !pendingIntent || isPending || running.current ||
      recoveredId.current === pendingIntent.id) return;
    // The durable ready status means this ID already has a stored result.
    recoveredId.current = pendingIntent.id;
    running.current = true;
    mutate({ intent: pendingIntent, replay: true, resultJson });
  }, [stage, pendingIntent, isPending, mutate, resultJson]);
  const activity = working ||
    (request.isPending ? (request.variables?.intent.delivered || stage === "ready" ? "Открываем сохранённое предложение…" :
      "Отправляем пожелания к дизайну…") :
      stage === "ready" ? "Предложение сохранено. Его можно открыть повторно." : undefined);
  const previous = pendingIntent ?? delivered;
  function submit(brief: string, replay: boolean) {
    if (running.current || isPending || working || (!replay && (!canStart || brief.trim().length < 3))) return;
    const intent = replay ? previous : { brief: brief.trim(), id: crypto.randomUUID(), delivered: false };
    if (!intent) return;
    running.current = true;
    if (!intent.delivered) rememberPending(intent);
    request.mutate({ intent, replay, resultJson: replay && intent.id === activeId ? resultJson : undefined });
  }
  return { allowance, canStart, previous, submit, pending: isPending || Boolean(working), error: request.error, activity };
}

const resetDate = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long" });

type Editor = ReturnType<typeof useDesignSuggestion>;

export function DesignAllowanceStatus({ editor, id }: { editor: Editor; id?: string }) {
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
          "Один готовый вариант расходует одну правку." : "Готовые варианты можно применять.")}
        {data.remaining === 0 && !data.reserved && <> <Link href="/billing/plan" className={styles.inlineLink}>Условия тарифа</Link></>}
      </p>
    </> : allowance.isError ? <p>Не удалось загрузить остаток ИИ-правок. Ручные изменения доступны.</p>
      : <p>Проверяем остаток ИИ-правок…</p>}
  </div>;
}

export function MaxDesignSuggestion({ editor, brief, busy, label, showPrevious = true }: {
  editor: ReturnType<typeof useDesignSuggestion>; brief: string; busy: boolean; label: string; showPrevious?: boolean;
}) {
  const hint = useId();
  const { allowance, previous } = editor;
  const uncertain = previous && !previous.delivered;
  const pending = busy || editor.pending;
  // An ambiguous retry uses the original intent even when the last unit is held.
  const retrySame = Boolean(uncertain && brief.trim() === previous.brief);
  return <div className={styles.designAllowance}>
    <DesignAllowanceStatus editor={editor} id={hint} />
    {editor.activity && <p className={styles.designProgress} role="status">{editor.activity}</p>}
    <div className={styles.projectActions}>
      <Button type="button" aria-describedby={hint}
        disabled={pending || brief.trim().length < 3 || (!editor.canStart && !retrySame)}
        data-product-action="edit_design" onClick={() => editor.submit(brief, retrySame)}>
        {editor.pending ? "Готовим предложение…" : retrySame ? "Повторить запрос" :
          previous?.delivered && previous.brief === brief.trim() ? "Предложить другой вариант" : label}
      </Button>
      {previous && !retrySame && (!previous.delivered || showPrevious) &&
        <Button type="button" variant="outline" disabled={pending} onClick={() => editor.submit(previous.brief, true)}>
          {previous.delivered ? "Открыть последнее предложение" : "Повторить предыдущий запрос"}
        </Button>}
      {allowance.isError && <Button type="button" variant="outline" disabled={allowance.isFetching}
        onClick={() => void allowance.refetch()}>Проверить остаток</Button>}
    </div>
    {editor.error && <p role="alert">{describeApiError(editor.error)}</p>}
  </div>;
}
