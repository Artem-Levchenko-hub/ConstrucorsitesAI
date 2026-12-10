import type { BillingPlan } from "./api/account";

const plurals = new Intl.PluralRules("ru");
const forms = { edits: ["правка", "правки", "правок"], generations: ["генерация", "генерации", "генераций"] } as const;
export function allowanceCount(value: number, kind: keyof typeof forms) {
  const form = plurals.select(value);
  return `${value} ${forms[kind][form === "one" ? 0 : form === "few" ? 1 : 2]}`;
}
function count(value: unknown): number | undefined {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : undefined;
}
export function planAllowances(plan: BillingPlan) {
  const lifetime = plan.code === "free";
  return { lifetime,
    generations: count(plan.entitlements[lifetime ? "initial_generations_lifetime" : "initial_generations_monthly"]),
    edits: count(plan.entitlements[lifetime ? "edits_lifetime" : "edits_monthly"]),
  };
}
export function modulePlanRows(plan: BillingPlan) {
  const { design_edits: design, business_actions_lifetime: actions } = plan;
  return [
    { key: "design", label: design.period === "lifetime" ? "ИИ-правок дизайна за всё время" : "ИИ-правок дизайна в месяц", value: String(design.limit) },
    { key: "business-actions", label: "Заказов и записей суммарно", value: actions === null ? "Без лимита тарифа" : String(actions) },
  ];
}
export function planAllowanceRows(plan: BillingPlan) {
  const { lifetime, generations, edits } = planAllowances(plan);
  const period = lifetime ? "за всё время" : "в месяц";
  return [
    ...(generations === undefined ? [] : [{ key: "generations", label: `Генераций ${period}`, value: generations }]),
    ...(edits === undefined ? [] : [{ key: "edits", label: `Правок ${period}`, value: edits }]),
    ...(generations === undefined && count(plan.entitlements.generation_messages_lifetime) !== undefined
      ? [{ key: "legacy-messages", label: "Сообщений для генерации за всё время", value: Number(plan.entitlements.generation_messages_lifetime) }] : []),
  ];
}
export function planAllowanceDescription(plan: BillingPlan) {
  const { lifetime, generations, edits } = planAllowances(plan);
  const modules = modulePlanRows(plan).map(row => `${row.label} — ${row.value}`);
  if (generations !== undefined && edits !== undefined) modules.push(
    `Генератор приложений — ${allowanceCount(generations, "generations")} и ${allowanceCount(edits, "edits")} ${lifetime ? "на аккаунт" : "в месяц"}`,
  );
  return modules.join(". ");
}
export function planPeriodDescription(plan: BillingPlan) {
  return plan.code === "free"
    ? "Бесплатные лимиты даются один раз на аккаунт и не обновляются каждый месяц."
    : "Месячные лимиты обновляются после каждой успешной ежемесячной оплаты тарифа.";
}
export function packageAllowanceDescription(item: { edit_units?: number; edits_only?: boolean }) {
  const units = count(item.edit_units);
  if (units === undefined) return undefined;
  return item.edits_only
    ? `${allowanceCount(units, "edits")} существующих приложений. Новые проекты не включены.`
    : `${allowanceCount(units, "edits")}. Первичная генерация расходует 5 правок. Пакет не добавляет мест для проектов.`;
}
