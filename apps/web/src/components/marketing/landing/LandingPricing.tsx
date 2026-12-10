import { ArrowRight } from "lucide-react";
import Link from "next/link";

import type { BillingPlan } from "@/lib/api/account";
import { planAllowanceRows, planPeriodDescription } from "@/lib/billing-allowances";

const PLAN_CODES = ["free", "pro", "business"] as const;
const money = new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", maximumFractionDigits: 2,
});
const LIMIT_ROWS = [
  ["max_projects", "Проектов"],
  ["static_publish_slots", "Публикаций"],
  ["team_seats", "Мест в команде"],
] as const;

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isAmount(value: unknown): value is string {
  return typeof value === "string" && /^\d+(\.\d+)?$/.test(value)
    && Number.isFinite(Number(value));
}

function isPlan(value: unknown): value is BillingPlan {
  if (!value || typeof value !== "object") return false;
  const plan = value as Partial<BillingPlan>;
  const entitlements = plan.entitlements;
  if (
    typeof plan.id !== "string" || !plan.id.trim()
    || typeof plan.name !== "string" || !plan.name.trim()
    || !PLAN_CODES.some(code => code === plan.code)
    || !Number.isSafeInteger(plan.version) || Number(plan.version) < 1
    || plan.billing_interval !== "month"
    || !isAmount(plan.price_rub) || !isAmount(plan.included_credit_rub)
    || !entitlements || typeof entitlements !== "object" || Array.isArray(entitlements)
  ) return false;
  const limit = (value: unknown) => value === null || isCount(value);
  return ["max_projects", "static_publish_slots"].every(key => limit(entitlements[key]))
    && ["team_seats", "always_on_slots"].every(key => entitlements[key] === undefined || limit(entitlements[key]))
    && ["initial_generations_lifetime", "edits_lifetime", "initial_generations_monthly", "edits_monthly", "generation_messages_lifetime"]
      .every(key => entitlements[key] === undefined || isCount(entitlements[key]))
    && (entitlements.integrations === undefined || typeof entitlements.integrations === "boolean");
}

function orderedCatalog(plans: BillingPlan[] | null): BillingPlan[] | null {
  if (!Array.isArray(plans) || plans.length !== PLAN_CODES.length) return null;
  const catalog = Array.from(plans);
  if (
    !catalog.every(isPlan)
    || new Set(catalog.map(plan => plan.code)).size !== PLAN_CODES.length
  ) return null;
  return catalog.sort((left, right) => PLAN_CODES.indexOf(left.code) - PLAN_CODES.indexOf(right.code));
}

export function LandingPricing({ plans, signedIn = false }: { plans: BillingPlan[] | null; signedIn?: boolean }) {
  const catalog = orderedCatalog(plans);
  const planPath = "/billing/plan";
  const accountHref = signedIn ? planPath : `/login?next=${planPath}`;
  return (
    <section id="pricing" className="yl-section yl-section--tint yl-pricing" data-marketing-section="pricing" aria-labelledby="landing-pricing-heading">
      <div className="yl-wrap yl-head yl-head--center">
        <h2 id="landing-pricing-heading">Тарифы для вашего приложения</h2>
      </div>
      <div className="yl-wrap yl-plans" oai-annotation-container="">
        {catalog ? catalog.map(plan => {
          const isFree = plan.code === "free";
          const name = isFree ? "Бесплатный" : plan.name;
          const target = `${planPath}?plan=${plan.code}`;
          const href = signedIn ? target : isFree ? "/max/register" : `/login?next=${encodeURIComponent(target)}`;
          const { entitlements } = plan;
          const limitRow = (key: string, label: string) => {
            const value = entitlements[key];
            return value === undefined ? [] : [{
              key, label, value: value === null ? "Без ограничений" : String(value),
            }];
          };
          const rows = [
            ...LIMIT_ROWS.flatMap(([key, label]) => limitRow(key, label)),
            ...planAllowanceRows(plan),
            ...(typeof entitlements.integrations === "boolean" ? [{
              key: "integrations", label: "Подключение ЮKassa", value: entitlements.integrations ? "Да" : "Нет",
            }] : []),
            ...limitRow("always_on_slots", "Постоянно работающих приложений"),
          ];
          return (
            <article key={plan.id} className="yl-plan" oai-annotatable={name}>
              <h3 className="yl-plan-top">{name}</h3>
              <p className="yl-price">{money.format(Number(plan.price_rub))}<span>/ месяц</span></p>
              <ul role="list">
                {rows.map(row => <li key={row.key}><span>{row.label}: <strong>{row.value}</strong></span></li>)}
              </ul>
              <p className="yl-note">{planPeriodDescription(plan)}</p>
              <Link href={href} className="yl-cta yl-cta--outline yl-plan-cta" aria-label={`Выбрать тариф «${name}»`}>
                Выбрать тариф <ArrowRight size={16} aria-hidden="true" />
              </Link>
            </article>
          );
        }) : <div role="status" className="yl-plan">
          <h3>Не удалось загрузить тарифы</h3>
          <p>Обновите страницу или <Link href={accountHref} className="yl-quiet">откройте тарифы в аккаунте</Link>.</p>
        </div>}
      </div>
    </section>
  );
}
