import { ArrowRight } from "lucide-react";
import Link from "next/link";

import type { BillingPlan } from "@/lib/api/account";
import { planMetricFor } from "@/lib/product-metrics";
import { isPublicPlan } from "@/lib/billing-plan-contract";
import { modulePlanRows, planAllowanceRows, planPeriodDescription } from "@/lib/billing-allowances";

const PLAN_CODES = ["free", "pro", "business"] as const;
const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency",
  currency: "RUB",
  maximumFractionDigits: 0,
});
const kopecks = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });

function formatPrice(value: number) {
  return (Number.isInteger(value) ? rubles : kopecks).format(value);
}

const LIMIT_ROWS = [
  ["max_projects", "Проектов"],
  ["static_publish_slots", "Опубликованных приложений"],
] as const;

function orderedCatalog(plans: BillingPlan[] | null): BillingPlan[] | null {
  if (!Array.isArray(plans) || plans.length !== PLAN_CODES.length) return null;
  const catalog = Array.from(plans);
  if (!catalog.every(isPublicPlan) || new Set(catalog.map((plan) => plan.code)).size !== PLAN_CODES.length)
    return null;
  return catalog.sort((left, right) => PLAN_CODES.indexOf(left.code) - PLAN_CODES.indexOf(right.code));
}

type PlanRow = { key: string; label: string; value: string | number };

function PlanRows({ rows }: { rows: readonly PlanRow[] }) {
  return <ul role="list">
    {rows.map((row) => <li key={row.key}>
      <span>{row.label} <strong>{row.value}</strong></span>
    </li>)}
  </ul>;
}

export function LandingPricing({
  plans,
  signedIn = false,
  standalone = false,
  openCodeDemo = false,
}: {
  plans: BillingPlan[] | null;
  signedIn?: boolean;
  standalone?: boolean;
  openCodeDemo?: boolean;
}) {
  const catalog = orderedCatalog(plans);
  const planPath = "/billing/plan";
  const accountHref = signedIn ? planPath : `/login?next=${planPath}`;
  return (
    <section
      id="pricing"
      className={openCodeDemo ? "yl yl-section yl-section--tint yl-pricing" : "yl yl-section yl-pricing ym-pricing"}
      data-marketing-section="pricing"
      aria-labelledby="landing-pricing-heading"
    >
      <div className={standalone ? "sr-only" : openCodeDemo ? "yl-wrap yl-head yl-head--center" : "yl-wrap yl-head"}>
        <h2 id="landing-pricing-heading">{openCodeDemo ? "Тарифы для вашего приложения" : "Тарифы Yleum"}</h2>
        {!openCodeDemo && <p>Выберите, сколько приложений вы будете вести и как часто хотите менять их оформление с ИИ.</p>}
      </div>
      <div className="yl-wrap yl-plans" oai-annotation-container="">
        {catalog ? (
          catalog.map((plan) => {
            const isFree = plan.code === "free";
            const name = isFree ? "Бесплатный" : plan.name;
            const target = `${planPath}?plan=${plan.code}`;
            const href = signedIn
              ? target
              : isFree
                ? "/max/register"
                : `/login?next=${encodeURIComponent(target)}`;
            const { entitlements } = plan;
            const limitRow = (key: string, label: string) => {
              const value = entitlements[key];
              return value === undefined
                ? []
                : [
                    {
                      key,
                      label,
                      value: value === null ? "Без ограничений" : String(value),
                    },
                  ];
            };
            const projectLimits = LIMIT_ROWS.flatMap(([key, label]) => limitRow(key, label));
            const allowances = planAllowanceRows(plan);
            const integrations = typeof entitlements.integrations === "boolean"
              ? [{ key: "integrations", label: "Интеграции", value: entitlements.integrations ? "Да" : "Нет" }]
              : [];
            const rows = openCodeDemo
              ? [...projectLimits, ...limitRow("team_seats", "Мест в команде"), ...allowances, ...integrations,
                ...limitRow("always_on_slots", "Постоянно работающих приложений")]
              : [...projectLimits, ...modulePlanRows(plan)];
            const description = {
              free: "Чтобы попробовать на первых клиентах",
              pro: "Для нескольких проектов",
              business: "Для нескольких точек или брендов",
            }[plan.code];
            return (
              <article key={plan.id} className="yl-plan" oai-annotatable={name}>
                <h3 className="yl-plan-top">{name}</h3>
                {!openCodeDemo && <p>{description}</p>}
                <p className="yl-price">
                  {formatPrice(Number(plan.price_rub))}
                  <span> в месяц</span>
                </p>
                <PlanRows rows={rows} />
                {openCodeDemo ? <p className="yl-note">{planPeriodDescription(plan)}</p> : <details>
                  <summary>Интеграции и лимиты генератора</summary>
                  {!!integrations.length && <PlanRows rows={integrations} />}
                  {!!allowances.length && (
                    <>
                      <strong>Генератор приложений</strong>
                      <PlanRows rows={allowances} />
                      <p>{planPeriodDescription(plan)}</p>
                    </>
                  )}
                  {Number(plan.included_credit_rub) > 0 && (
                    <p>
                      На баланс поступит {formatPrice(Number(plan.included_credit_rub))} после каждой успешной
                      ежемесячной оплаты
                    </p>
                  )}
                </details>}
                <p className="yl-note">
                  {isFree
                    ? "Бесплатная публикация закрепляется за одним проектом. Удаление её не освобождает."
                    : "Автопродление можно подключить отдельно при оплате."}
                </p>
                <Link
                  data-product-action={planMetricFor(plan.code)} href={href}
                  className="yl-cta yl-cta--outline yl-plan-cta"
                  aria-label={`Выбрать тариф «${name}»`}
                >
                  Выбрать тариф <ArrowRight size={16} aria-hidden="true" />
                </Link>
              </article>
            );
          })
        ) : (
          <div role="status" className="yl-plan">
            <h3>Не удалось загрузить тарифы</h3>
            <p>
              Обновите страницу или{" "}
              <Link data-product-action="open_plan_account" href={accountHref} className="yl-quiet">
                откройте тарифы в аккаунте
              </Link>
              .
            </p>
          </div>
        )}
      </div>
      {catalog && !openCodeDemo && (
        <div className="yl-wrap ym-terms">
          <p>
            Сборка из модулей обходится без генерации кода. Лимиты генератора указаны отдельно. Для
            онлайн-оплаты нужен свой магазин ЮKassa. Услуги платёжного сервиса и внешнего ИИ-провайдера
            оплачиваются по их условиям.
          </p>
          <p>
            В ИИ-редакторе одна правка — один готовый вариант оформления. Просмотр и применение варианта,
            ручные изменения и технические повторы бесплатны. Лимит общий для проектов владельца.
          </p>
          <p>
            На бесплатном тарифе новые заказы и записи в новых модульных публикациях считаются вместе за всё время.
            Когда проба закончится, принятые заказы и записи останутся доступны.
            Цены указаны для новых подключений. Если у вас уже есть подписка, её условия и сумму продления
            смотрите в аккаунте.
          </p>
        </div>
      )}
    </section>
  );
}
