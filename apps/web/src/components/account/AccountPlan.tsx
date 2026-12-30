"use client";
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
  const historical = current && current.plan.code !== "free" && plans.data
    && !plans.data.some(plan => plan.id === current.plan.id);
  return <>
    <QueryError error={subscription.error} retry={() => void subscription.refetch()} />
    {subscription.isPending && <p role="status">Загружаем тариф…</p>}
    {current && <section id="current-plan" className="account-plan-current">
      <div>
        <p>Текущий тариф</p>
        <h2>{planDisplayName(current.plan)}</h2>
        <strong>{money(current.plan.price_rub)} / месяц</strong>
        <p>{current.current_period_end ? `Оплачен до ${date(current.current_period_end)}` : "Нет оплаченного периода"}</p>
        {historical && <p>У вас сохранены условия прежней версии тарифа. Стоимость действующей подписки указана выше; новые тарифы — ниже.</p>}
      </div>
      <div className="account-renewal">
        <span className="account-status pending">{current.cancel_at_period_end ? "Отменится в конце периода" : current.auto_renew ? "Автопродление включено" : "Без автопродления"}</span>
        {current.next_charge_at && <p>Следующее списание: {date(current.next_charge_at)}</p>}
        {current.auto_renew && <Button variant="outline" disabled={manage.isPending} data-product-action="renewal_disable" onClick={() => manage.mutate("cancel")}>Отменить автопродление</Button>}
        {current.can_restore && j.config.data?.auto_renew_available && <>
          <p>Восстановление разрешает ежемесячное списание стоимости тарифа.</p>
          <Button variant="outline" disabled={manage.isPending} data-product-action="renewal_enable" onClick={() => manage.mutate("restore")}>Согласен и восстановить автопродление</Button>
        </>}
        <QueryError error={manage.error} />{manage.isSuccess && <p role="status">Настройки подписки обновлены.</p>}
      </div>
    </section>}
    {current?.status === "past_due" && <p className="account-notice pending">Продление не прошло. Льготный период до {date(current.grace_period_ends_at)}.</p>}
    {current?.status === "paused" && <p className="account-notice pending">Подписка приостановлена.</p>}
    {current?.plan.code === "free" && <section className="account-panel">
      <h2>Пробный приём заказов и записей</h2>
      {trial.data && <p>Осталось <strong>{trial.data.remaining} из {trial.data.limit}</strong> на аккаунт.</p>}
      <p>Учитываются новые заказы и записи в новых модульных публикациях. Перенос и обработка принятых остаются доступны. На Pro и Business этого ограничения нет.</p>
      <QueryError error={trial.error} retry={() => void trial.refetch()} />
    </section>}
    <QueryError error={offer.error} retry={() => void offer.refetch()} />
    {personal && <section className="account-panel">
      <h2>Проверочная оплата</h2>
      <p>Разовая оплата {money(personal.price_rub)} для проверки платежа и письма о подтверждении.</p>
      <p>Действующая подписка, её срок, автопродление и пакеты не изменятся. Доступно до {date(personal.expires_at)}.</p>
      <Button disabled={!j.config.data?.enabled || j.locked} data-product-action="test_payment_select" onClick={() => j.choose({ kind: "test", code: "payment_test", title: "Проверочная оплата", price: personal.price_rub, offerId: personal.id, credit: "0" })}>Проверить оплату за {money(personal.price_rub)}</Button>
    </section>}
    <section className="account-panel">
      <h2>Выберите подходящий тариф</h2>
      <p>Для сборки из модулей смотрите число проектов и публикаций. Сотрудников добавляют в самом приложении.</p>
      <p>ИИ-правки дизайна включены в тариф и общие для всех ваших проектов. Одна правка расходуется, когда готов вариант. Применение и ручное оформление бесплатны.</p>
      <QueryError error={plans.error} retry={() => void plans.refetch()} />
      <QueryError error={j.config.error} retry={() => void j.config.refetch()} />
      <div className="account-plans" oai-annotation-container="">{plans.data?.map(plan => {
        const active = current?.plan.id === plan.id;
        const requested = requestedId === plan.id;
        return <article key={plan.id} className={active ? "current" : ""} oai-annotatable={planDisplayName(plan)}
          data-requested={requested || undefined} tabIndex={requested ? -1 : undefined}
          aria-label={requested ? `Тариф «${planDisplayName(plan)}»` : undefined}
          ref={requested ? requestedCard : undefined}>
          <h3>{plan.name}</h3>
          {active && <span className="account-status success">Текущий</span>}
          <p className="account-plan-price">{money(plan.price_rub)}
            <small>в месяц</small>
          </p>
          <dl>
            <div>
              <dt>Проектов</dt>
              <dd>{limit(plan.entitlements.max_projects)}</dd>
            </div>
            {plan.entitlements.static_publish_slots !== undefined && <div>
              <dt>Публикаций</dt>
              <dd>{limit(plan.entitlements.static_publish_slots)}</dd>
            </div>}
            {[...modulePlanRows(plan), ...planAllowanceRows(plan)].map(row => <div key={row.key}><dt>{row.label}</dt><dd>{row.value}</dd></div>)}
            {typeof plan.entitlements.integrations === "boolean" && <div>
              <dt>Интеграции</dt>
              <dd>{plan.entitlements.integrations ? "Да" : "Нет"}</dd>
            </div>}
          </dl>
          <p className="account-hint">{planPeriodDescription(plan)}</p>
          {requested && plan.code === "free" && current && current.plan.code !== "free" &&
            <a data-product-action="manage_subscription" href="#current-plan" className="text-accent underline">Управление текущей подпиской</a>}
          {plan.code !== "free" && <Button variant={active ? "outline" : "primary"} disabled={active || !current || !j.config.data?.enabled || j.planChoiceLocked} data-product-action={planMetricFor(plan.code)} onClick={() => j.choose({ kind: "plan", code: plan.code, title: plan.name, price: plan.price_rub, credit: plan.included_credit_rub, allowance: planAllowanceDescription(plan) })}>{active ? "Текущий тариф" : `Выбрать ${plan.name}`}</Button>}</article>;
      })}</div>
      {j.config.data && !j.config.data.enabled && <p className="account-notice pending">{j.config.data.reason ?? "Платёжный сервис недоступен"}</p>}
      <p className="account-hint">Тариф активируется после подтверждения оплаты. {j.availableRenewal ? "Автопродление можно выбрать при оплате." : "Оплата за один месяц, без автопродления."}</p>
    </section>
  </>;
}
