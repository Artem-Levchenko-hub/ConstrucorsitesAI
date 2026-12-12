"use client";

import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { sectionHref } from "@/lib/modular/navigation";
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

class PaymentNotFound extends Error {}

async function transaction({ actor, kind, subject, expectedAmount, pendingIntent }: ModuleTransactionProps, action: Action, receiptEmail?: string) {
  const response = await fetch("/api/omnia/integrations/module-transaction", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ expectedActor: actor, payload: {
      kind, subject, action,
      ...(action==="notify"?{}:{expected_amount:expectedAmount}),
      ...(action==="payment-start"?{pending_intent:pendingIntent??null}:{}),
      ...(receiptEmail ? { receipt_email: receiptEmail } : {}),
    } }),
  });
  const result = await response.json().catch(() => null);
  if (!response.ok) {
    if (action === "payment-status" && result?.error?.code === "not_found") {
      throw new PaymentNotFound("Платёж пока не найден. Если деньги уже списаны, передайте номер счёта владельцу.");
    }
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
  const router=useRouter();
  const [resume,setResume]=useState(false);
  const [busy, setBusy] = useState(false);
  const active = useRef(false);
  const [message, setMessage] = useState("");
  const [payment, setPayment] = useState<TransactionResult | undefined>(() => props.paidOnline ? { status: "succeeded" } : undefined);
  const [email, setEmail] = useState("");

  async function check(action: "payment-start" | "payment-status") {
    if (active.current || (props.paidOnline && action === "payment-start")) return;
    active.current = true;
    setBusy(true);
    setMessage("");
    try {
      const current = await transaction(
        props, action, action === "payment-start" ? email.trim() : undefined,
      );
      setPayment(current);
      setResume(false);
      if (current.status === "succeeded" && !props.paidOnline) {
        router.replace(sectionHref("payments", { kind: props.kind, subject: props.subject }), { scroll: false });
      }
      if (current.status === "succeeded" || current.status === "canceled") router.refresh();
      if (current.status === "succeeded") {
        setMessage("Оплата подтверждена.");
      } else if (current.status === "canceled") {
        setMessage("Платёж отменён. Можно получить новую ссылку.");
      } else {
        setMessage(current.status === "pending" && paymentLink(current.confirmation_url)
          ? "Ссылка на текущий платёж готова." : "Ожидаем подтверждения оплаты.");
      }
    } catch (error) {
      // Never retain an old checkout link after an inconclusive status check.
      setPayment(undefined);
      setResume(Boolean(props.pendingIntent) && error instanceof PaymentNotFound);
      router.refresh();
      setMessage(error instanceof Error ? error.message : "Проверьте статус оплаты перед повтором.");
    } finally {
      active.current = false;
      setBusy(false);
    }
  }

  const pending=Boolean(props.pendingIntent);
  const canStart = !props.paidOnline && Boolean(props.expectedAmount) && (!pending||resume) && (!payment || payment.status === "canceled");
  const link = payment?.status === "pending" ? paymentLink(payment.confirmation_url) : null;
  const receiptStatus = payment?.status === "succeeded" ? payment.receipt_registration : null;
  return <form className={styles.form} onSubmit={event => {
    event.preventDefault();
    if (!busy && canStart) void check("payment-start");
  }}>
    {pending&&<small style={{overflowWrap:"anywhere"}}>Открыт платёж. Сначала проверьте его статус. Если деньги уже списаны, не платите повторно. Передайте владельцу номер счёта · {props.subject}</small>}
    {pending&&resume&&<small>Если вы ещё не платили, можно запросить ссылку для этой же операции. Укажите прежнюю почту.</small>}
    {link && <a data-visual-primary="" className={styles.primary} href={link} target="_blank" rel="noopener noreferrer">Продолжить оплату</a>}
    {canStart && <>
        <label>Эл. почта для чека
          <input type="email" autoComplete="email" required maxLength={254} value={email}
            onChange={event => setEmail(event.currentTarget.value)} />
        </label>
        <button data-visual-primary="" type="submit" disabled={busy}>{pending?"Получить ссылку на этот платёж":"Оплатить онлайн"}</button>
      </>}
    {((pending || payment || props.paidOnline) && (payment?.status !== "succeeded" || receiptStatus === "pending" || (props.paidOnline && !receiptStatus))) &&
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
    <button type="button" className={styles.secondaryAction} disabled={busy} onClick={() => void send()}>Получить статус в чате</button>
    {message && <p role="status">{message}</p>}
  </div>;
}
