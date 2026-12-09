"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import styles from "@/app/module-app.module.css";

// Recovery uses the same durable identity. The broker cannot dispatch a paid
// request in this mode, even after its short-lived result cache expires.
export function useAnswer(actor: string) {
  const busy = useRef(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const router = useRouter();
  async function run(
    make: () => Promise<{ id: string; chat: boolean; generation?: string | null } | null>,
    check: boolean,
  ) {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError("");
    try {
      const target = await make();
      if (!target) throw new Error("Проверьте данные и обновите страницу.");
      const { id, chat } = target;
      const response = await fetch("/api/omnia/integrations/ai", {
        method: "POST",
        credentials: "same-origin",
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expectedActor: actor,
          payload: {
            message: chat ? "Ответить на вопрос" : "Подготовить результат по анкете",
            idempotency_key: (chat ? "module-chat:" : "module-form-task:") + id,
            context: {
              task: "module_chat_v1",
              recover_only: check,
              ...(chat ? { turn_id: id } : { form_submission_id: id, generation: target.generation }),
            },
          },
        }),
        signal: AbortSignal.timeout(60000),
      }).catch(() => null);
      if (!response?.ok) {
        const data = await response?.json().catch(() => null);
        const code = data?.error?.code;
        const reason =
          code === "ai_integration_required"
            ? "Помощник ещё не подключён."
            : code === "integration_credentials_invalid" || code === "integration_credentials_corrupted"
              ? "Владельцу нужно проверить подключение помощника."
              : code === "rate_limited"
                ? "Лимит запросов исчерпан. Попробуйте позже."
                : code === "validation_failed"
                  ? "Проверьте объём переданных данных."
                  : check
                    ? "Ответ пока не поступил. Новый запрос не отправляли."
                    : "Проверьте историю. Повторно запрос не отправляли.";
        setError(reason);
      }
    } catch {
      setError("Обновите страницу и проверьте историю перед отправкой.");
    } finally {
      busy.current = false;
      setPending(false);
      router.refresh();
    }
  }
  return { run, pending, error };
}

export function AnswerAction({
  actor,
  id,
  chat,
  sent,
  generation,
  hasRun = true,
}: {
  hasRun?: boolean;
  actor: string;
  id: string;
  chat: boolean;
  sent: boolean;
  generation?: string | null;
}) {
  const { run, pending, error } = useAnswer(actor);
  const [consent, setConsent] = useState(false);
  return (
    <div className={styles.form}>
      {hasRun && (
        <>
          <button
            type="button"
            className={styles.secondaryAction}
            disabled={pending}
            onClick={() => run(async () => ({ id, chat, generation }), true)}
          >
            Проверить ответ
          </button>
          <small>Проверка бесплатна. Откроем сохранённый результат, если он уже поступил.</small>
        </>
      )}
      {!sent && (
        <>
          <label className={styles.check}>
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
            Отправить данные ИИ-провайдеру. Запрос может расходовать баланс владельца.
          </label>
          <button
            type="button"
            disabled={!consent || pending}
            onClick={() => run(async () => ({ id, chat, generation }), false)}
          >
            {chat ? "Отправить помощнику" : "Подготовить результат"}
          </button>
        </>
      )}
      {pending && <p role="status">Ждём ответ…</p>}
      {error && <p role="status">{error}</p>}
    </div>
  );
}
