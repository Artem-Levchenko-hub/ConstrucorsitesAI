"use client";

import { useState, useRef } from "react";
import { useRouter } from "next/navigation";
import { useAnswer } from "./controls";
import styles from "@/app/module-app.module.css";

export function AssistantChat({
  actor,
  days,
  save,
}: {
  actor: string;
  days: number;
  save: (actor: string, text: string, forward: boolean) => Promise<string | null>;
}) {
  const [text, setText] = useState("");
  const [status, setStatus] = useState("");
  const [sending, setSending] = useState(false);
  const locked = useRef(false);
  const { run, pending, error } = useAnswer(actor);
  const router = useRouter();
  async function submit(forward: boolean) {
    if (locked.current || !text.trim()) return;
    locked.current = true;
    setSending(true);
    setStatus("");
    try {
      const id = await save(actor, text, forward);
      if (!id) {
        setStatus("Проверьте текст вопроса.");
        return;
      }
      setText("");
      if (forward) {
        setStatus("Вопрос передан сотруднику. Ответ появится здесь.");
        router.refresh();
      } else await run(async () => ({ id, chat: true }), false);
    } catch {
      setStatus("Проверьте историю перед повторной отправкой.");
      router.refresh();
    } finally {
      locked.current = false;
      setSending(false);
    }
  }
  return (
    <form
      className={styles.form}
      onSubmit={(event) => {
        event.preventDefault();
        void submit(false);
      }}
    >
      <label>
        Ваш вопрос
        <textarea
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={sending}
          required
          maxLength={4000}
          placeholder="Например, можно ли перенести запись?"
        />
      </label>
      <small>
        Помощник отправит вопрос и до четырёх предыдущих ответов с вопросами ИИ-провайдеру. Сотрудник увидит
        только переданный ему вопрос. История доступна {days} сут.
      </small>
      <button data-visual-primary="" disabled={sending || !text.trim()}>{pending ? "Ждём ответ…" : "Спросить помощника"}</button>
      <button
        type="button"
        className={styles.secondaryAction}
        disabled={sending || !text.trim()}
        onClick={() => submit(true)}
      >
        Спросить сотрудника без ИИ
      </button>
      {(status || error) && <p role="status">{status || error}</p>}
    </form>
  );
}
