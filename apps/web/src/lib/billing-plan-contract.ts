import type { BillingPlan } from "./api/account";

function isCount(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
}

function isAmount(value: unknown): value is string {
  return typeof value === "string" && /^\d+(\.\d+)?$/.test(value) && Number.isFinite(Number(value));
}

export function isPublicPlan(value: unknown): value is BillingPlan {
  if (!value || typeof value !== "object") return false;
  const plan = value as Partial<BillingPlan>;
  const entitlements = plan.entitlements;
  if (
    typeof plan.id !== "string" ||
    !plan.id.trim() ||
    typeof plan.name !== "string" ||
    !plan.name.trim() ||
    !["free", "pro", "business"].includes(String(plan.code)) ||
    !Number.isSafeInteger(plan.version) ||
    Number(plan.version) < 1 ||
    plan.billing_interval !== "month" ||
    !isAmount(plan.price_rub) ||
    !isAmount(plan.included_credit_rub) ||
    !entitlements ||
    typeof entitlements !== "object" ||
    Array.isArray(entitlements)
  )
    return false;
  if (!plan.design_edits || !isCount(plan.design_edits.limit) ||
      plan.design_edits.period !== (plan.code === "free" ? "lifetime" : "subscription") ||
      (plan.code === "free" ? !isCount(plan.business_actions_lifetime) : plan.business_actions_lifetime !== null))
    return false;
  const limit = (value: unknown) => value === null || isCount(value);
  return (
    ["max_projects", "static_publish_slots"].every((key) => limit(entitlements[key])) &&
    ["team_seats", "always_on_slots"].every(
      (key) => entitlements[key] === undefined || limit(entitlements[key]),
    ) &&
    [
      "initial_generations_lifetime",
      "edits_lifetime",
      "initial_generations_monthly",
      "edits_monthly",
      "generation_messages_lifetime",
    ].every((key) => entitlements[key] === undefined || isCount(entitlements[key])) &&
    (entitlements.integrations === undefined || typeof entitlements.integrations === "boolean")
  );
}
