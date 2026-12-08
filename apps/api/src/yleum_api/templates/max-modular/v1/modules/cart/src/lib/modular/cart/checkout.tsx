"use client";

import { useRef, useState, useTransition, type FormEvent } from "react";
import { useRouter } from "next/navigation";
import { rubles } from "@/lib/modular/money";
import styles from "@/app/module-app.module.css";

type Result = { href: string } | { message: string };

export function Checkout({ request, quote, amount, available, cafe, hasPayments, fallbackAction, submitAction }: {
  request: string; quote: string; amount: number; available: boolean; cafe: boolean; hasPayments: boolean;
  fallbackAction: (form: FormData) => Promise<void>;
  submitAction: (form: FormData) => Promise<Result>;
}) {
  const router = useRouter();
  const [time, setTime] = useState("");
  const [note, setNote] = useState("");
  const [message, setMessage] = useState("");
  const [sending, setSending] = useState(false);
  const [refreshing, transition] = useTransition();
  const lock = useRef(false);
  // A lost response must retry the same checkout, even after a parent refresh.
  const [key] = useState(request);
  const busy = sending || refreshing;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || lock.current || !available) return;
    const data = new FormData(event.currentTarget);
    lock.current = true;
    setSending(true);
    setMessage("");
    try {
      const result = await submitAction(data);
      if ("href" in result) {
        transition(() => router.push(result.href));
      } else {
        setMessage(result.message);
        transition(() => router.refresh());
      }
    } catch {
      setMessage("Не получили подтверждение. Проверьте свои заказы. Если заказа нет, повторите отправку здесь.");
    } finally {
      lock.current = false;
      setSending(false);
    }
  }
  return <form className={`${styles.form} ${styles.checkout}`} action={fallbackAction} onSubmit={submit} aria-busy={busy}>
    <input type="hidden" name="request" value={key} />
    <input type="hidden" name="quote" value={quote} />
    <p className={styles.summaryLine}><span>Итого</span><strong>{rubles.format(amount / 100)}</strong></p>
    {cafe && <>
      <label>Когда удобно забрать?
        <input name="time" value={time} onChange={event => setTime(event.target.value)} maxLength={64} placeholder="Например, сегодня к 14:30" />
        <small>Пожелание для кафе. Перед визитом дождитесь статуса «Готов к выдаче».</small>
      </label>
      <label>Комментарий для кафе<textarea name="note" value={note} onChange={event => setNote(event.target.value)} maxLength={300} rows={2} placeholder="Необязательно" /></label>
    </>}
    <p>Самовывоз{hasPayments && amount > 0 ? " · Оплата после оформления" : ""}</p>
    {!available && <p>Проверьте количество и уберите недоступные позиции выше.</p>}
    {message && <p role="status" className={styles.lineWarning}>{message}</p>}
    <button type="submit" disabled={busy || !available}>{busy ? "Проверяем заказ…" : `Заказать за ${rubles.format(amount / 100)}`}</button>
  </form>;
}
