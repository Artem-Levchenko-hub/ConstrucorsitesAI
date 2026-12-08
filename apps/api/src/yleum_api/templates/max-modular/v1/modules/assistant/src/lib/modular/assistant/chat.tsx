"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import styles from "@/app/module-app.module.css";

type Turn = { role: "user" | "assistant"; content: string };
type Attempt = { message: string; key: string; context: Turn[] };
type ChatFailure = { message: string; uncertain: boolean };
const failureMessages: Record<string, string> = {
  ai_integration_required: "Владелец ещё не подключил помощника.",
  integration_credentials_invalid: "Владельцу нужно проверить подключение помощника.",
  integration_credentials_corrupted: "Владельцу нужно обновить подключение помощника.",
  rate_limited: "Помощник занят. Попробуйте чуть позже.",
  validation_failed: "Проверьте текст сообщения.",
};

export function AssistantChat({ actor }: { actor: string }) {
  const [history, setHistory] = useState<Turn[]>([]);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<ChatFailure>();
  const [retry, setRetry] = useState<Attempt>();
  const sending = useRef(false);
  const latest = useRef<HTMLLIElement>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  useEffect(() => {
    latest.current?.scrollIntoView({ block: "start" });
  }, [history]);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = message.trim();
    if (!text || sending.current) return;
    const attempt = retry?.message === text ? retry : {
      message: text, key: crypto.randomUUID(),
      context: history.slice(-8).map(turn => ({ ...turn, content: turn.content.slice(0, 4000) })),
    };
    sending.current = true;
    setRetry(attempt);
    setPending(true);
    setFailure(undefined);
    try {
      const response = await fetch("/api/omnia/integrations/ai", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expectedActor: actor, payload: {
          message: attempt.message, idempotency_key: attempt.key,
          context: { task: "module_chat_v1", history: attempt.context },
        } }),
        signal: AbortSignal.timeout(48_000),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok || typeof data?.answer !== "string" || !data.answer.trim()) {
        const code = typeof data?.error?.code === "string" ? data.error.code : "";
        const reason = Object.hasOwn(failureMessages, code) ? failureMessages[code] : undefined;
        const uncertain = code === "integration_operation_conflict" || !data || response.status >= 500;
        setFailure({
          message: reason ?? (uncertain ? "Ответ ещё недоступен. Можно проверить этот запрос." : "Ответ недоступен. Проверьте подключение помощника."),
          uncertain,
        });
        return;
      }
      setHistory(current => [...current,
        { role: "user", content: text }, { role: "assistant", content: data.answer.trim() },
      ]);
      setMessage("");
      setRetry(undefined);
    } catch {
      setFailure({ message: "Связь прервалась. Можно проверить ответ на то же сообщение.", uncertain: true });
    } finally {
      sending.current = false;
      setPending(false);
    }
  }

  function reset() {
    if (sending.current) return;
    setConfirmReset(false);
    setHistory([]);
    setMessage("");
    setRetry(undefined);
    setFailure(undefined);
  }

  const checking = failure?.uncertain && retry?.message === message.trim();
  return <div className={styles.chat}>
    {history.length > 0 ? <>
      <div className={styles.chatTools}>
        {confirmReset ? <div>
          <p>Начать новый диалог? Текущая переписка исчезнет с экрана.</p>
          <div className={styles.heroActions}>
            <button type="button" className={styles.secondary} onClick={() => setConfirmReset(false)}>Остаться</button>
            <button type="button" disabled={pending} onClick={reset}>Начать заново</button>
          </div>
        </div> : <button type="button" className={styles.secondary} disabled={pending} onClick={() => setConfirmReset(true)}>Новый диалог</button>}
      </div>
      <ol className={styles.transcript} aria-label="Диалог с помощником" aria-live="polite">
      {history.map((turn, index) => <li key={index} ref={index === history.length - 1 ? latest : undefined} className={styles.chatTurn} data-speaker={turn.role}>
        <strong>{turn.role === "assistant" ? "Помощник" : "Вы"}</strong>
        <p className={styles.chatText}>{turn.content}</p>
      </li>)}
      </ol>
    </> : <div className={styles.chatIntro}>
      <strong>Чем помочь?</strong>
      <p>Переписка доступна, пока открыт этот экран. Сохраните важные ответы перед выходом.</p>
      <button className={styles.secondary} type="button" disabled={pending || Boolean(message.trim())} onClick={() => setMessage("Что вы умеете и с чего начать?")}>Что умеет помощник?</button>
    </div>}
    <form className={styles.form} onSubmit={send}>
      <label>Сообщение<textarea value={message} onChange={event => { setMessage(event.target.value); setFailure(undefined); }}
        rows={2} maxLength={4000} required disabled={pending} placeholder="Ваш вопрос" /></label>
      {pending && <p role="status">Помощник готовит ответ…</p>}
      {failure && <p className={styles.lineWarning} role="status">{failure.message}</p>}
      <div className={styles.chatActions}>
        <small>Сообщение получит ИИ-провайдер приложения.</small>
        <button disabled={pending || !message.trim()}>{pending ? "Ожидаем ответ…" : checking ? "Проверить ответ" : "Отправить"}</button>
      </div>
    </form>
  </div>;
}
