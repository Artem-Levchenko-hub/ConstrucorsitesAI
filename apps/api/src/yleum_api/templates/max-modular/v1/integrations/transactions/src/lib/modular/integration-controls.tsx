"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import type { ModuleTransactionProps } from "@/lib/modular/actor";
import styles from "@/app/module-app.module.css";

type Action = "payment-start" | "payment-status" | "notify";

async function transaction({ actor, kind, subject }: ModuleTransactionProps, action: Action, receiptEmail?: string) {
  const response = await fetch("/api/omnia/integrations/module-transaction", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expectedActor: actor, payload: {
      kind, subject, action, ...(receiptEmail ? { receipt_email: receiptEmail } : {}),
    } }),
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
  const [email, setEmail] = useState("");

  async function check(action: "payment-start" | "payment-status") {
    setBusy(true);
    setMessage("");
    try {
      const { status, confirmation_url } = await transaction(
        props, action, action === "payment-start" ? email.trim() : undefined,
      );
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

  return <form className={styles.form} onSubmit={event => {
    event.preventDefault();
    if (!busy && !link) void check("payment-start");
  }}>
    {link ? <a href={link} target="_blank" rel="noopener noreferrer">Перейти к оплате</a>
      : <>
        <label>Эл. почта для чека
          <input type="email" autoComplete="email" required maxLength={254} value={email}
            onChange={event => setEmail(event.currentTarget.value)} />
        </label>
        <button type="submit" disabled={busy}>Оплатить онлайн</button>
      </>}
    <button type="button" disabled={busy} onClick={() => void check("payment-status")}>Проверить оплату</button>
    {message && <p role="status">{message}</p>}
  </form>;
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
