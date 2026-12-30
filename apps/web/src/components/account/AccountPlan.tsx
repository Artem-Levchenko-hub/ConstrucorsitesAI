"use client";
import { ArrowRight, Check, ChevronDown, Info } from "lucide-react";
import { PlanMark } from "./PlanMark";
import type { BillingPlan } from "@/lib/api/account";
import { planMetricFor } from "@/lib/product-metrics";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef } from "react";
import { Button } from "@/components/ui/button";
import { getBusinessTrial, getBillingPurchaseOffer, getSubscription, listBillingPlans, manageSubscription } from "@/lib/api/account";
import type { PaymentJourney } from "./PaymentCheckout";
import { date, money, planDisplayName, QueryError } from "./account-presentation";
import { modulePlanRows, planAllowanceDescription, planAllowanceRows, planPeriodDescription } from "@/lib/billing-allowances";
// Historical plans can store `null` for "no limit"; a missing key is unknown.
const limit = (value: unknown) => value === null ? "Без ограничений" : value === undefined ? "—" : String(value);
function PlanLimits({ plan }: { plan: BillingPlan }) {
  const { max_projects, static_publish_slots, integrations } = plan.entitlements;
  const [design, actions] = modulePlanRows(plan);
  return <>
    <dl className="plan-metrics">
      <div><dt>Проектов</dt><dd>{limit(max_projects)}</dd></div>
      {static_publish_slots !== undefined &&
        <div><dt>Публикаций</dt><dd>{limit(static_publish_slots)}</dd></div>}
      <div><dt>{design.label}</dt><dd>{design.value}</dd></div>
    </dl>
    <details className="plan-details">
      <summary>Все условия<ChevronDown size={16} aria-hidden="true" /></summary>
      <dl>
        {[actions, ...planAllowanceRows(plan)].map(row =>
          <div key={row.key}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}
        {typeof integrations === "boolean" && <div><dt>Интеграции</dt><dd>{integrations ? "Да" : "Нет"}</dd></div>}
      </dl>
      <p>{planPeriodDescription(plan)}</p>
    </details>
  </>;
}

export function AccountPlan({ journey: j }: { journey: PaymentJourney }) {
  const client = useQueryClient();
  const params = useSearchParams();
  const requestedCard = useRef<HTMLElement>(null);
  const plans = useQuery({ queryKey: ["billing-plans"], queryFn: listBillingPlans });
  const subscription = useQuery({ queryKey: ["billing-subscription"], queryFn: getSubscription });
  const offer = useQuery({ queryKey: ["billing-purchase-offer", j.accountKey], queryFn: getBillingPurchaseOffer, staleTime: 0, gcTime: 0 });
  const manage = useMutation({ mutationFn: manageSubscription, onSuccess: updated => client.setQueryData(["billing-subscription"], updated) });
  const current = subscription.data;
  const trial = useQuery({ queryKey: ["business-trial", j.accountKey], queryFn: getBusinessTrial,
    enabled: current?.plan.code === "free", retry: false });
  const personal = !offer.isError ? offer.data : null;
  const requestedCode = params.get("payment") ? null : params.get("plan");
  const requestedId = plans.data?.find(plan => plan.code === requestedCode)?.id;
  useEffect(() => {
    if (requestedId) requestedCard.current?.focus();
  }, [requestedId]);
  const historical = current && current.plan.code !== "free" && Number(current.plan.price_rub) > 0 && plans.data
    && !plans.data.some(plan => plan.id === current.plan.id);
  return <>
    <QueryError error={subscription.error} retry={() => void subscription.refetch()} />
    {subscription.isPending && <p role="status">Загружаем тариф…</p>}
    {current && <section id="current-plan" className="account-plan-current">
      <div className="plan-active-info">
        <p>Текущий тариф</p>
        <h2>{planDisplayName(current.plan)}</h2>
        <strong>{money(current.plan.price_rub)} / месяц</strong>
        {current.current_period_end && <p>Действует до {date(current.current_period_end)}</p>}
        {historical && <p>У вас сохранены условия прежней версии тарифа.</p>}
      </div>
      {(Number(current.plan.price_rub) > 0 || current.auto_renew || current.can_restore || current.cancel_at_period_end || current.next_charge_at) && <div className="account-renewal">
        <span className="account-status pending">{current.cancel_at_period_end ? "Отменится в конце периода" : current.auto_renew ? "Автопродление включено" : "Без автопродления"}</span>
        {current.next_charge_at && <p>Следующее списание: {date(current.next_charge_at)}</p>}
        {current.auto_renew && <Button variant="outline" disabled={manage.isPending} data-product-action="renewal_disable" onClick={() => manage.mutate("cancel")}>Отменить автопродление</Button>}
        {current.can_restore && j.config.data?.auto_renew_available && <>
          <p>Восстановление разрешает ежемесячное списание стоимости тарифа.</p>
          <Button variant="outline" disabled={manage.isPending} data-product-action="renewal_enable" onClick={() => manage.mutate("restore")}>Согласен и восстановить автопродление</Button>
        </>}
        <QueryError error={manage.error} />{manage.isSuccess && <p role="status">Настройки подписки обновлены.</p>}
      </div>}
    </section>}
    {current?.status === "past_due" && <p className="account-notice pending">Продление не прошло. Льготный период до {date(current.grace_period_ends_at)}.</p>}
    {current?.status === "paused" && <p className="account-notice pending">Подписка приостановлена.</p>}
    {current?.plan.code === "free" && <div className="plan-trial">
      <details>
        <summary>Заказы и записи {trial.data && <strong>Осталось {trial.data.remaining} из {trial.data.limit}</strong>}<ChevronDown size={16} aria-hidden="true" /></summary>
        <p>Лимит общий для аккаунта. Учитываются новые заказы и записи в новых модульных публикациях. Принятые можно обрабатывать и переносить. На Pro и Business лимита нет.</p>
      </details>
      <QueryError error={trial.error} retry={() => void trial.refetch()} />
    </div>}
    <QueryError error={offer.error} retry={() => void offer.refetch()} />
    {personal && <section className="account-panel">
      <h2>Проверочная оплата</h2>
      <p>Разовая оплата {money(personal.price_rub)} для проверки платежа и письма о подтверждении.</p>
      <p>Действующая подписка, её срок, автопродление и пакеты не изменятся. Доступно до {date(personal.expires_at)}.</p>
      <Button disabled={!j.config.data?.enabled || j.locked} data-product-action="test_payment_select" onClick={() => j.choose({ kind: "test", code: "payment_test", title: "Проверочная оплата", price: personal.price_rub, offerId: personal.id, credit: "0" })}>Проверить оплату за {money(personal.price_rub)}</Button>
    </section>}
    <section className="plan-catalog" aria-labelledby="plan-catalog-title">
      <header>
        <h2 id="plan-catalog-title">Тарифы</h2>
        {j.config.data && !j.availableRenewal && <span>Платные тарифы на месяц, без автопродления</span>}
      </header>
      {plans.isPending && <p role="status">Загружаем тарифы…</p>}
      {plans.data?.length === 0 && <p role="status">Пока нет доступных тарифов.</p>}
      <QueryError error={plans.error} retry={() => void plans.refetch()} />
      <QueryError error={j.config.error} retry={() => void j.config.refetch()} />
      <div className="account-plans" oai-annotation-container="">{plans.data?.map(plan => {
        const active = current?.plan.id === plan.id;
        const requested = requestedId === plan.id;
        return <article key={plan.id} data-plan={plan.code} className={active ? "current" : undefined} oai-annotatable={planDisplayName(plan)}
          data-requested={requested || undefined} tabIndex={requested ? -1 : undefined}
          aria-label={requested ? `Тариф «${planDisplayName(plan)}»` : undefined}
          ref={requested ? requestedCard : undefined}>
          <div className="plan-identity">
            <PlanMark code={plan.code} />
            <h3>{planDisplayName(plan)}</h3>
            <p className="account-plan-price">{money(plan.price_rub)}<small>{plan.code === "free" ? " бесплатно" : " / мес."}</small></p>
          </div>
          <PlanLimits plan={plan} />
          {active
            ? <div className="plan-selected"><Check size={16} aria-hidden="true" />Текущий тариф</div>
            : plan.code !== "free" && <Button className="plan-select" disabled={!current || !j.config.data?.enabled || j.planChoiceLocked}
                data-product-action={planMetricFor(plan.code)}
                onClick={() => j.choose({ kind: "plan", code: plan.code, title: plan.name, price: plan.price_rub, credit: plan.included_credit_rub, allowance: planAllowanceDescription(plan) })}>
                Выбрать {plan.name}<ArrowRight aria-hidden="true" />
              </Button>}
          {requested && plan.code === "free" && current && current.plan.code !== "free" &&
            <a data-product-action="manage_subscription" href="#current-plan" className="text-accent underline">Управление текущей подпиской</a>}
        </article>;
      })}</div>
      {j.config.data && !j.config.data.enabled && <p className="account-notice pending">{j.config.data.reason ?? "Платежи ещё не подключены"}</p>}
      <details className="plan-help">
        <summary><Info size={16} aria-hidden="true" />Как расходуются ИИ-правки?<ChevronDown size={16} aria-hidden="true" /></summary>
        <p>ИИ-правки дизайна включены в тариф и общие для всех проектов. Одна правка списывается за готовый вариант. Применение и ручные изменения бесплатны.</p>
      </details>
    </section>
  </>;
}
