"use client";

import { useState, type FormEvent } from "react";
import styles from "@/app/module-app.module.css";

type Turn = { role: "user" | "assistant"; content: string };

export function AssistantChat({ actor }: { actor: string }) {
  const [history, setHistory] = useState<Turn[]>([]);
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState<{ message: string; key: string }>();

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const text = message.trim();
    if (!text || pending) return;
    const key = retry?.message === text ? retry.key : crypto.randomUUID();
    setRetry({ message: text, key });
    setPending(true);
    setError("");
    try {
      const response = await fetch("/api/omnia/integrations/ai", {
        method: "POST", credentials: "same-origin", cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expectedActor: actor, payload: {
          message: text, idempotency_key: key,
          context: { task: "module_chat_v1", history: history.slice(-6).map(turn => ({ ...turn, content: turn.content.slice(0, 1800) })) },
        } }),
        signal: AbortSignal.timeout(48_000),
      });
      const data = await response.json();
      if (!response.ok || typeof data?.answer !== "string") {
        setError(response.status === 409 && data?.error?.code === "ai_integration_required"
          ? "Владелец ещё не подключил помощника." : "Ответ пока недоступен. Можно проверить ещё раз.");
        return;
      }
      setHistory(current => [...current,
        { role: "user", content: text }, { role: "assistant", content: data.answer },
      ]);
      setMessage("");
      setRetry(undefined);
    } catch {
      setError("Ответ пока недоступен. Можно проверить ещё раз.");
    } finally {
      setPending(false);
    }
  }

  return <>
    {history.length > 0 && <ol className={styles.list} aria-label="Диалог с помощником" aria-live="polite">
      {history.map((turn, index) => <li key={index} className={styles.item}>
        <h3>{turn.role === "assistant" ? "Помощник" : "Вы"}</h3>
        <p className={styles.chatText}>{turn.content}</p>
      </li>)}
    </ol>}
    <form className={styles.form} onSubmit={send}>
      <label>Сообщение<textarea value={message} onChange={event => setMessage(event.target.value)} maxLength={4000} required disabled={pending} /></label>
      <small>Сообщения отправляются ИИ-провайдеру, которого подключил владелец.</small>
      {error && <p role="status">{error}</p>}
      <button disabled={pending || !message.trim()}>{pending ? "Ожидаем ответ…" : "Отправить"}</button>
    </form>
  </>;
}
