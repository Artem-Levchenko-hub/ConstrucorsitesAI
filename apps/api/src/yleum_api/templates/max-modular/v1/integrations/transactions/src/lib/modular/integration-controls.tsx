"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import type { ModuleTransactionProps } from "@/lib/modular/actor";
import styles from "@/app/module-app.module.css";

type Action = "payment-start" | "payment-status" | "notify";
type TransactionResult = {
  status: string;
  confirmation_url?: string | null;
  receipt_registration?: "pending" | "succeeded" | "canceled" | null;
};

const receiptMessages = {
  pending: "Чек предоплаты формируется.",
  succeeded: "Чек предоплаты зарегистрирован.",
  canceled: "Чек предоплаты не зарегистрирован. Обратитесь в поддержку приложения.",
};

async function transaction({ actor, kind, subject }: ModuleTransactionProps, action: Action, receiptEmail?: string) {
  const response = await fetch("/api/omnia/integrations/module-transaction", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expectedActor: actor, payload: {
      kind, subject, action, ...(receiptEmail ? { receipt_email: receiptEmail } : {}),
    } }),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    const message = result?.error?.code === "integration_operation_unknown"
      ? "Сервис ещё не подтвердил операцию. Перед повтором проверьте её статус."
      : result?.error?.message;
    throw new Error(typeof message === "string" ? message : "Сервис временно недоступен.");
  }
  if (!result || typeof result.status !== "string") throw new Error("Сервис временно недоступен.");
  return result as TransactionResult;
}

function paymentLink(value: TransactionResult["confirmation_url"]) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export function OnlinePayment(props: ModuleTransactionProps) {
  const router = useRouter();
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  const [message, setMessage] = useState("");
  const [payment, setPayment] = useState<TransactionResult | undefined>(() => props.paidOnline ? { status: "succeeded" } : undefined);
  const [email, setEmail] = useState("");

  async function check(action: "payment-start" | "payment-status") {
    if (active.current || ((props.paidOnline || props.statusOnly) && action === "payment-start")) return;
    active.current = true;
    setBusy(true);
    setMessage("");
    try {
      const current = await transaction(
        props, action, action === "payment-start" ? email.trim() : undefined,
      );
      setPayment(current);
      if (current.status === "succeeded") {
        setMessage("Оплата подтверждена.");
        if (props.statusOnly) router.refresh();
      } else if (current.status === "canceled") {
        setMessage(props.statusOnly ? "Платёж отменён." : "Платёж отменён. Можно получить новую ссылку.");
        if (props.statusOnly) router.refresh();
      } else {
        setMessage(current.status === "pending" && paymentLink(current.confirmation_url)
          ? "Ссылка на текущий платёж готова." : "Ожидаем подтверждения оплаты.");
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Не удалось проверить оплату.");
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  const canStart = !props.statusOnly && !props.paidOnline && (!payment || payment.status === "canceled");
  const link = !props.statusOnly && payment?.status === "pending" ? paymentLink(payment.confirmation_url) : null;
  const receiptStatus = payment?.status === "succeeded" ? payment.receipt_registration : null;
  return <form className={styles.form} onSubmit={event => {
    event.preventDefault();
    if (!busy && canStart) void check("payment-start");
  }}>
    {link && <a className={styles.primary} href={link} target="_blank" rel="noopener noreferrer">Продолжить оплату</a>}
    {canStart && <>
        <label>Эл. почта для чека
          <input type="email" autoComplete="email" required maxLength={254} value={email}
            onChange={event => setEmail(event.currentTarget.value)} />
        </label>
        <button type="submit" disabled={busy}>Оплатить онлайн</button>
      </>}
    {(payment?.status !== "succeeded" || receiptStatus === "pending" || (props.paidOnline && !receiptStatus)) &&
      <button className={styles.secondaryAction} type="button" disabled={busy} onClick={() => void check("payment-status")}>
        {props.paidOnline || receiptStatus === "pending" ? "Проверить чек" : "Проверить оплату"}
      </button>}
    {(message || receiptStatus) && <div role="status">
      {message && <p>{message}</p>}
      {receiptStatus && <p>{receiptMessages[receiptStatus]}</p>}
    </div>}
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
