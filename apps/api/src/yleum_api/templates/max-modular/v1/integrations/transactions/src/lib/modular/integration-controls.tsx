"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import type { ModuleTransactionProps } from "@/lib/modular/actor";
import styles from "@/app/module-app.module.css";

type Action = "payment-start" | "payment-status" | "notify";

async function transaction({ actor, kind, subject }: ModuleTransactionProps, action: Action) {
  const response = await fetch("/api/omnia/integrations/module-transaction", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expectedActor: actor, payload: { kind, subject, action } }),
  });
  const result = await response.json();
  if (!response.ok) {
    const message = result.error?.code === "integration_operation_unknown"
      ? "Сервис ещё не подтвердил операцию. Перед повтором проверьте её статус."
      : result.error?.message;
    throw new Error(typeof message === "string" ? message : "Сервис временно недоступен.");
  }
  return result as { status: string; confirmation_url?: string };
}

function paymentLink(value: string | undefined) {
  if (!value) return null;
  const url = new URL(value);
  return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
}

export function OnlinePayment(props: ModuleTransactionProps) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [link, setLink] = useState<string | null>(null);

  async function check(action: "payment-start" | "payment-status") {
    setBusy(true);
    setMessage("");
    try {
      const { status, confirmation_url } = await transaction(props, action);
      if (status === "succeeded") {
        setLink(null);
        setMessage("Оплата подтверждена.");
        router.refresh();
      } else if (status === "canceled") {
        setLink(null);
        setMessage("Платёж отменён. Можно создать новую ссылку.");
      } else {
        if (action === "payment-start") setLink(paymentLink(confirmation_url));
        setMessage("Ожидаем подтверждения оплаты.");
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось проверить оплату.");
    } finally {
      setBusy(false);
    }
  }

  return <div className={styles.form}>
    {link ? <a href={link} target="_blank" rel="noopener noreferrer">Перейти к оплате</a>
      : <button type="button" disabled={busy} onClick={() => void check("payment-start")}>Оплатить онлайн</button>}
    <button type="button" disabled={busy} onClick={() => void check("payment-status")}>Проверить оплату</button>
    {message && <p role="status">{message}</p>}
  </div>;
}

export function MaxReceipt(props: ModuleTransactionProps) {
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  async function send() {
    setBusy(true);
    try {
      await transaction(props, "notify");
      setMessage("Статус отправлен в чат MAX.");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось отправить статус.");
    } finally {
      setBusy(false);
    }
  }

  return <div className={styles.form}>
    <button type="button" disabled={busy} onClick={() => void send()}>Получить статус в чате</button>
    {message && <p role="status">{message}</p>}
  </div>;
}
