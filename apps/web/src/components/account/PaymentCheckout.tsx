"use client";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { ChevronDown, LockKeyhole, CircleCheck, CircleHelp, Clock3, LoaderCircle, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { createPayment, createSubscriptionCheckout, createTestPayment, getPaymentConfig, listPayments, lookupSubscriptionCheckout } from "@/lib/api/account";
import { ApiError } from "@/lib/api/client";
import { date, money, paymentState } from "./account-presentation";
import { paymentConfirmationDescription, paymentTitle } from "./payment-presentation";
import { refreshOwnerAllowances } from "@/lib/owner-chat-quota";
import "./account-billing.css";
import { PlanMark } from "./PlanMark";

export type CheckoutSelection = { kind: "topup" | "plan" | "test"; code: string; title: string; price: string; credit: string; allowance?: string; offerId?: string };
type Attempt = { key: string; selection: CheckoutSelection; autoRenew: boolean; paymentId?: string };
function sameProduct(first: CheckoutSelection, second: CheckoutSelection) {
  return first.kind === second.kind && first.code === second.code && first.offerId === second.offerId;
}
function readAttempt(storageKey: string): Attempt | null {
  const value = localStorage.getItem(storageKey);
  if (!value) return null;
  const a = JSON.parse(value) as Attempt | null;
  const selection = a?.selection;
  const validProduct = selection?.kind === "test"
    ? selection.code === "payment_test" && typeof selection.offerId === "string" && Boolean(selection.offerId)
    : selection && ["topup", "plan"].includes(selection.kind) &&
      ["start", "pro", "business"].includes(selection.code) && selection.offerId === undefined;
  if (!a || !a.key || !selection || !validProduct ||
    typeof a.autoRenew !== "boolean" || !Number.isFinite(Number(selection.price)) ||
    !Number.isFinite(Number(selection.credit)) || (selection.allowance !== undefined && (typeof selection.allowance !== "string" || selection.allowance.length > 500))) throw new Error("Не удалось прочитать незавершённый заказ. Проверьте операции перед новой оплатой.");
  return a;
}
export function usePaymentJourney(email: string, subscriptionPage = false) {
  const client = useQueryClient();
  const params = useSearchParams();
  const returnedId = params.get("payment");
  const storageKey = `max-checkout:${email}`;
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [lastPaymentId, setLastPaymentId] = useState<string | null>(null);
  const [selection, setSelection] = useState<CheckoutSelection | null>(null);
  const [autoRenew, setAutoRenew] = useState(false);
  const [ready, setReady] = useState(false);
  const [storageError, setStorageError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [checkingCheckout, setCheckingCheckout] = useState(false);
  const [checkoutError, setCheckoutError] = useState<string | null>(null);
  const [statusNote, setStatusNote] = useState<string | null>(null);
  const lock = useRef(false);
  const activePrincipal = useRef<string | null>(email);
  const confirmed = useRef(new Set<string>());
  const config = useQuery({ queryKey: ["payment-config"], queryFn: getPaymentConfig });
  useLayoutEffect(() => {
    activePrincipal.current = email;
    return () => { activePrincipal.current = null; };
  }, [email]);
  useEffect(() => {
    const load = () => {
      try { setAttempt(readAttempt(storageKey)); setStorageError(null); }
      catch (e) { setStorageError(e instanceof Error ? e.message : "Хранилище заказа недоступно"); }
      setReady(true);
    };
    load(); window.addEventListener("storage", load);
    return () => window.removeEventListener("storage", load);
  }, [storageKey]);
  const planAttemptKey = attempt?.selection.kind === "plan" ? attempt.key : undefined;
  const lookupKey = ["subscription-checkout", email, planAttemptKey] as const;
  const lookup = useQuery({
    queryKey: lookupKey,
    queryFn: () => lookupSubscriptionCheckout(planAttemptKey),
    enabled: subscriptionPage && ready && config.data?.enabled === true,
    refetchInterval: query => query.state.data?.active ? 5000 : false,
  });
  const activeCheckout = lookup.data?.active;
  const underReview = Boolean(activeCheckout && lookup.data?.under_review);
  const recoveredAttempt = lookup.data?.attempt;
  const paymentId = returnedId || attempt?.paymentId || recoveredAttempt?.id || activeCheckout?.id || lastPaymentId;
  const refreshSubscription = subscriptionPage && (!returnedId || activeCheckout?.id === returnedId);
  const payments = useQuery({
    queryKey: ["payments"], queryFn: listPayments, enabled: Boolean(paymentId),
    refetchInterval: query => {
      const payment = query.state.data?.find(p => p.id === paymentId);
      return paymentId && !paymentState(payment?.status ?? "").terminal ? 5000 : false;
    },
  });
  const matchedOrder = [recoveredAttempt, activeCheckout].find(p => p?.id === paymentId);
  const listedOrder = payments.data?.find(p => p.id === paymentId);
  const payment = listedOrder && paymentState(listedOrder.status).terminal ? listedOrder : matchedOrder ?? listedOrder;
  const resultRequest = matchedOrder && !lookup.isError ? { isError: false, isPending: false } : payments;
  const availableRenewal = config.data?.auto_renew_available === true;
  const serverBlocker = selection?.kind === "plan" && activeCheckout &&
    activeCheckout.id !== (attempt?.paymentId ?? recoveredAttempt?.id) ? activeCheckout : null;
  const checkoutBlocked = Boolean((selection && attempt && !sameProduct(selection, attempt.selection)) ||
    serverBlocker || (underReview && selection?.kind === "plan"));
  const observedOpenId = useRef<string | null>(null);
  useEffect(() => {
    if (!lookup.isSuccess) return;
    const previousId = observedOpenId.current;
    observedOpenId.current = activeCheckout?.id ?? null;
    if (previousId && !activeCheckout && !recoveredAttempt && !attempt) {
      // A checkout opened in another browser ended. Confirm its outcome
      // before offering a second purchase of the now-current plan.
      setLastPaymentId(previousId);
      setSelection(current => current?.kind === "plan" ? null : current);
      void client.invalidateQueries({ queryKey: ["payments"] });
      void client.invalidateQueries({ queryKey: ["billing-subscription"] });
    }
  }, [lookup.isSuccess, activeCheckout, recoveredAttempt, attempt, client]);
  useEffect(() => {
    if (!payment || resultRequest.isError) return;
    if (payment.status === "succeeded" && !confirmed.current.has(payment.id)) {
      confirmed.current.add(payment.id);
      if (payment.purpose === "payment_test") {
        void client.invalidateQueries({ queryKey: ["billing-purchase-offer", email] });
      } else {
        void client.invalidateQueries({ queryKey: ["wallet"] });
        void client.invalidateQueries({ queryKey: ["billing-subscription"] });
        void client.invalidateQueries({ queryKey: ["billing-design-allowance"] });
        void client.invalidateQueries({ queryKey: ["business-trial"] });
        refreshOwnerAllowances(client);
      }
    }
  }, [payment, resultRequest.isError, client, email]);
  useEffect(() => {
    if (!attempt) return;
    const confirmedAttempt = [recoveredAttempt, payments.data?.find(p => p.id === attempt.paymentId)]
      .find(p => p && paymentState(p.status).terminal);
    if (!confirmedAttempt) return;
    try {
      const saved = readAttempt(storageKey);
      if (saved && saved.key !== attempt.key) {
        // eslint-disable-next-line react-hooks/set-state-in-effect
        setAttempt(saved);
        return;
      }
      if (saved) localStorage.removeItem(storageKey);
      setAttempt(null);
      setLastPaymentId(confirmedAttempt.id);
      setSelection(current => confirmedAttempt.status === "succeeded" || !current ||
        sameProduct(current, attempt.selection) ? null : current);
    } catch { setStorageError("Не удалось обновить сохранённый заказ. Проверьте операции перед новой оплатой."); }
  }, [attempt, recoveredAttempt, payments.data, storageKey]);
  function choose(next: CheckoutSelection) {
    if (!ready || storageError || pending || (attempt && next.kind !== "plan") || !config.data?.enabled) return;
    const retry = attempt && sameProduct(next, attempt.selection) ? attempt : null;
    setSelection(retry?.selection ?? next);
    setAutoRenew(retry?.autoRenew ?? false);
    setError(null); setCheckoutError(null); setStatusNote(null);
  }
  function resume() {
    if (!attempt) return;
    setSelection(attempt.selection); setAutoRenew(attempt.selection.offerId ? false : attempt.autoRenew); setError(null);
  }
  async function pay() {
    if (lock.current || !selection || checkoutBlocked || checkingCheckout || !config.data?.enabled || storageError) return;
    lock.current = true; setPending(true); setError(null);
    let submitted: Attempt | null = null;
    let retrying = false;
    try {
      // Persist BEFORE contacting the backend. A timeout, navigation or reload
      // must never silently turn a retry into a fresh charge.
      const stored = readAttempt(storageKey);
      retrying = Boolean(stored);
      if (stored?.key !== attempt?.key || (stored && !sameProduct(stored.selection, selection))) {
        setAttempt(stored);
        setSelection(null);
        setCheckoutError("Заказ изменился в другой вкладке. Проверьте статус и выберите тариф ещё раз.");
        return;
      }
      const current = stored ?? { key: crypto.randomUUID(), selection, autoRenew: selection.kind === "plan" && availableRenewal && autoRenew };
      localStorage.setItem(storageKey, JSON.stringify(current)); setAttempt(current);
      submitted = current;
      const result = current.selection.kind === "topup"
        ? await createPayment(current.selection.code, current.key)
        : current.selection.kind === "test"
          ? await createTestPayment(current.selection.offerId!, current.key)
          : await createSubscriptionCheckout(current.selection.code as "pro" | "business", current.autoRenew, current.key, current.selection.price);
      // The server order survives navigation. Only its original mounted owner
      // may update the browser or follow its confirmation link; keep the saved
      // idempotency key so that owner can recover it on their next visit.
      if (activePrincipal.current !== email) return;
      const latest = readAttempt(storageKey);
      if (latest?.key !== current.key) {
        setAttempt(latest);
        setSelection(null);
        void client.invalidateQueries({ queryKey: ["subscription-checkout", email] });
        return;
      }
      const updated = { ...current, paymentId: result.id };
      setLastPaymentId(result.id);
      localStorage.setItem(storageKey, JSON.stringify(updated)); setAttempt(updated);
      void client.invalidateQueries({ queryKey: ["payments"] });
      if (selection.kind === "plan") void client.invalidateQueries({ queryKey: ["subscription-checkout", email] });
      if (result.confirmation_url && !paymentState(result.status).terminal) window.location.assign(result.confirmation_url);
      else if (!paymentState(result.status).terminal) setError("Сервер не вернул ссылку для оплаты. Проверяем статус заказа; повторный запрос использует тот же заказ.");
      else setSelection(null);
    } catch (e) {
      if (activePrincipal.current !== email) return;
      if (submitted?.selection.kind === "plan")
        void client.invalidateQueries({ queryKey: ["subscription-checkout", email] });
      // Plan conflicts and the explicit test marker follow the existing-key
      // lookup, so even a retry proves no payment exists for this intent.
      // A generic conflict or a consent check on a retry cannot prove the
      // original order was rejected. Keep those keys for recovery.
      const rejectedBeforeCreation = submitted && !submitted.paymentId &&
        e instanceof ApiError && e.status === 409 && (
          (submitted.selection.kind === "plan" && (
            e.code === "subscription_already_active" ||
            e.code === "subscription_plan_not_purchasable" ||
            e.code === "subscription_auto_renew_unavailable" ||
            (e.code === "subscription_checkout_in_progress" && !retrying && e.details?.subscription_checkout_not_created === true) ||
            (e.code === "subscription_consent_required" && !retrying)
          )) ||
          (submitted.selection.kind === "test" && e.code === "conflict" && e.details?.payment_test_not_created === true)
        );
      if (submitted && rejectedBeforeCreation) {
        if (e instanceof ApiError && e.code === "subscription_auto_renew_unavailable") {
          setAutoRenew(false);
          void client.invalidateQueries({ queryKey: ["payment-config"] });
        }
        try {
          const saved = readAttempt(storageKey);
          if (saved?.key === submitted.key) {
            localStorage.removeItem(storageKey);
            setAttempt(null);
          } else setAttempt(saved);
        } catch {
          setStorageError("Не удалось обновить сохранённый заказ. Проверьте операции перед новой оплатой.");
        }
      }
      setError(e instanceof Error ? e.message : "Не удалось начать оплату. Проверьте статус перед повтором.");
    }
    finally { lock.current = false; if (activePrincipal.current === email) setPending(false); }
  }
  async function checkCheckout() {
    if (!subscriptionPage || checkingCheckout) return;
    setCheckingCheckout(true);
    setCheckoutError(null);
    setStatusNote(null);
    try {
      const result = await lookupSubscriptionCheckout(planAttemptKey, true);
      if (activePrincipal.current !== email) return;
      await client.cancelQueries({ queryKey: lookupKey, exact: true });
      if (activePrincipal.current !== email) return;
      client.setQueryData(lookupKey, result);
      if (result.active) setStatusNote(result.active.confirmation_url
        ? "Заказ всё ещё ожидает оплаты в ЮKassa."
        : "Проверяем заказ. Если статус не меняется, напишите в поддержку Yleum.");
      else if (planAttemptKey && !result.attempt) setStatusNote("На сервере заказ пока не найден. Откройте прежний заказ и повторите попытку.");
      void client.invalidateQueries({ queryKey: ["payments"] });
    } catch (e) {
      if (activePrincipal.current === email)
        setCheckoutError(e instanceof Error ? e.message : "Не удалось проверить заказ");
    } finally {
      if (activePrincipal.current === email) setCheckingCheckout(false);
    }
  }
  return {
    accountKey: email, config, attempt, selection, setSelection, autoRenew, setAutoRenew, pending, error, storageError,
    paymentId, payment, payments, resultRequest, choose, resume, pay, availableRenewal, refreshSubscription,
    checkingCheckout, checkoutError, statusNote, checkCheckout, activeCheckout, underReview, checkoutBlocked, subscriptionPage,
    planChoiceLocked: !ready || Boolean(storageError) || pending,
    locked: !ready || Boolean(storageError || attempt)
  };
}
export type PaymentJourney = ReturnType<typeof usePaymentJourney>;
function OrderSummary({ item }: { item: CheckoutSelection }) {
  const period = item.kind === "plan" ? "1 месяц" : item.kind === "test" ? "Разовая проверочная оплата" : "Разовое пополнение";
  return <>
    <div className="order-summary" data-plan={item.kind === "plan" ? item.code : undefined}>
      <PlanMark code={item.kind === "plan" ? item.code : "package"} />
      <div>
        <h3>{item.title}</h3>
        <DialogDescription>{period}</DialogDescription>
      </div>
      <strong><span className="sr-only">К оплате </span>{money(item.price)}</strong>
    </div>
    {item.kind === "test"
      ? <p className="account-hint">Действующая подписка, её срок, автопродление и пакеты не изменятся.</p>
      : <details className="order-includes" key={item.code}>
          <summary>Что входит<ChevronDown size={16} aria-hidden="true" /></summary>
          <p>{item.allowance ?? `По прежним условиям: ${money(item.credit)}`}</p>
        </details>}
  </>;
}

export function PaymentCheckout({ journey: j }: { journey: PaymentJourney }) {
  const state = paymentState(j.payment?.status ?? "");
  const ResultIcon = j.resultRequest.isError ? CircleHelp : j.resultRequest.isPending ? LoaderCircle
    : j.payment?.status === "succeeded" ? CircleCheck : j.payment?.status === "refunded" ? RotateCcw
      : state.terminal ? X : j.payment && ["pending", "waiting_for_capture"].includes(j.payment.status) ? Clock3 : CircleHelp;
  const resultTitle = j.resultRequest.isError ? "Не удалось проверить оплату" : j.resultRequest.isPending ? "Проверяем результат оплаты…"
    : !j.payment ? "Платёж не найден" : state.label;
  const reviewMessage = "Проверяем заказ с ЮKassa. Если статус не меняется, напишите в поддержку Yleum.";
  const resultDescription = j.underReview && j.activeCheckout?.id === j.paymentId
    ? reviewMessage : paymentConfirmationDescription(j.payment, j.resultRequest);
  return <>
    {j.storageError && <div role="alert" className="account-notice error">{j.storageError}</div>}
    {j.paymentId && <section className={`account-payment-result account-payment-confirmation ${j.resultRequest.isError ? "error" : state.tone}`} aria-live="polite">
      <div className="account-payment-result-icon"><ResultIcon size={24} aria-hidden="true" /></div>
      <div className="account-payment-result-content">
        <h2>{resultTitle}</h2>
        <p>{resultDescription}</p>
        {j.payment && !j.resultRequest.isError && <div className="account-payment-result-purchase"><span>{paymentTitle(j.payment)}</span><strong>{money(j.payment.amount_rub)}</strong></div>}
        <details className="account-payment-result-details"><summary>Детали платежа</summary><small>Заказ: {j.paymentId}</small>{j.payment && <time dateTime={j.payment.created_at}>{date(j.payment.created_at)}</time>}</details>
      </div>
      <div className="account-actions">
        <Button variant="outline" disabled={j.payments.isFetching || j.checkingCheckout} data-product-action="checkout_refresh" onClick={() => void (j.refreshSubscription ? j.checkCheckout() : j.payments.refetch())}>Проверить статус</Button>
        {j.payment?.confirmation_url && !state.terminal && !j.resultRequest.isError && <a className="account-link-button" data-product-action="checkout_provider" href={j.payment.confirmation_url}>Продолжить в ЮKassa</a>}
        <Link data-product-action="open_transactions" href="/billing/transactions">Операции →</Link>
      </div>
    </section>}
    {j.activeCheckout && j.activeCheckout.id !== j.paymentId && <div className="account-attempt">
      <p>Ожидает оплаты · {paymentTitle(j.activeCheckout)}</p>
      {j.activeCheckout.confirmation_url && <a className="account-link-button" href={j.activeCheckout.confirmation_url}>Продолжить в ЮKassa</a>}
      <Button variant="outline" disabled={j.checkingCheckout} onClick={() => void j.checkCheckout()}>Проверить статус заказа</Button>
    </div>}
    {j.checkoutError && !j.selection && <div role="alert" className="account-notice error">{j.checkoutError}</div>}
    {j.statusNote && !j.selection && (j.activeCheckout || j.attempt) && <p role="status" className="account-hint">{j.statusNote}</p>}
    {j.attempt && ((!j.activeCheckout?.confirmation_url && !j.underReview) || j.attempt.selection.kind !== "plan") && <div className="account-attempt">
      <p>Начат заказ «{j.attempt.selection.title}».</p>
      <Button variant="outline" data-product-action="checkout_resume" onClick={j.resume}>Продолжить незавершённую оплату</Button>
      {j.subscriptionPage && j.attempt.selection.kind === "plan" && !j.paymentId &&
        <Button variant="outline" disabled={j.checkingCheckout} onClick={() => void j.checkCheckout()}>Проверить статус заказа</Button>}
    </div>}
    <Dialog open={Boolean(j.selection)} onOpenChange={open => { if (!open) j.setSelection(null); }}>
      <DialogContent data-max-studio className="account-dialog order-sheet">
        <DialogTitle>Проверка заказа</DialogTitle>
        {j.selection && <>
          <OrderSummary item={j.selection} />
          {j.selection.kind === "plan" && j.availableRenewal && !j.checkoutBlocked && <label className="account-consent">
            <input type="checkbox" checked={j.autoRenew} disabled={Boolean(j.attempt) || j.pending} onChange={e => j.setAutoRenew(e.target.checked)} />
            <span>Включить автопродление. Разрешаю ежемесячное списание стоимости тарифа с сохранённого способа оплаты. Согласие можно отозвать в разделе «Тариф».</span>
          </label>}
          {j.selection.kind === "plan" && !j.availableRenewal && !j.checkoutBlocked &&
            <p className="account-hint">{j.attempt?.autoRenew
              ? "Ранее вы выбрали автопродление. Сначала проверьте статус этого заказа."
              : "Автопродления нет. Продлить можно вручную."}</p>}
          {!j.checkoutBlocked && <p className="order-offer">Переходя к оплате, вы принимаете <Link href="/legal/offer" target="_blank" rel="noopener noreferrer">публичную оферту</Link>.</p>}
          {j.error && <p role="alert" className="account-notice error">{j.error}</p>}
          {!j.config.data?.enabled && <p className="account-notice pending">{j.config.data?.reason ?? "Платёжный сервис недоступен"}</p>}
          {j.checkoutBlocked && <div className="account-notice pending">
            <p>{j.underReview ? reviewMessage : <>Открыт заказ «{j.activeCheckout ? paymentTitle(j.activeCheckout) : j.attempt?.selection.title}». Новый заказ станет доступен после завершения или отмены этой оплаты.</>}</p>
            {j.checkoutError && <p role="alert">{j.checkoutError}</p>}
            {j.statusNote && !j.underReview && <p role="status">{j.statusNote}</p>}
            {j.activeCheckout?.confirmation_url && <a className="account-link-button" href={j.activeCheckout.confirmation_url}>Открыть предыдущую оплату · {money(j.activeCheckout.amount_rub)}</a>}
          </div>}
          <div className="order-actions">
            {j.checkoutBlocked && j.attempt && j.attempt.selection.kind !== "plan"
              ? <Button onClick={j.resume}>Продолжить заказ</Button>
              : j.checkoutBlocked
              ? <Button disabled={j.checkingCheckout} onClick={() => void j.checkCheckout()}>{j.checkingCheckout ? "Проверяем…" : "Проверить статус заказа"}</Button>
              : <Button disabled={j.checkingCheckout || j.pending || !j.config.data?.enabled || Boolean(j.storageError)} data-product-action="checkout_start" onClick={() => void j.pay()}>{j.pending ? <LoaderCircle className="motion-safe:animate-spin" aria-hidden="true" /> : <LockKeyhole aria-hidden="true" />}Перейти к оплате в ЮKassa{j.pending ? "…" : ""}</Button>}
            {j.selection.kind === "plan" && <Button variant="ghost" disabled={j.pending} onClick={() => j.setSelection(null)}>К выбору тарифа</Button>}
          </div>
          {!j.checkoutBlocked && <p className="order-note">{j.selection.kind === "plan" ? "Тариф активируется после подтверждения оплаты." : "После оплаты мы проверим результат в ЮKassa."}</p>}
        </>}
      </DialogContent>
    </Dialog>
  </>;
}
