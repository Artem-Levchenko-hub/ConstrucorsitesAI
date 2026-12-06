"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";

export function RunFormTask({ actor, submission }: { actor: string; submission: string }) {
  const running = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const router = useRouter();

  async function run() {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/omnia/integrations/ai", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ expectedActor: actor, payload: {
          message: "Подготовить результат по анкете",
          idempotency_key: `module-form-task:${submission}`,
          context: { task: "module_chat_v1", form_submission_id: submission },
        } }),
      });
      if (!response.ok) {
        const data = await response.json().catch(() => null);
        const message = data?.error?.message;
        throw new Error(typeof message === "string" ? message : "Не удалось выполнить ИИ-задачу");
      }
      router.refresh();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Не удалось выполнить ИИ-задачу");
    } finally {
      running.current = false;
      setBusy(false);
    }
  }

  return <div>
    <button type="button" onClick={run} disabled={busy}>{busy ? "Готовим результат…" : "Запустить ИИ по анкете"}</button>
    <p>Ответы из анкеты получит ИИ-провайдер, которого подключил владелец.</p>
    {error && <p role="alert">{error}</p>}
  </div>;
}
