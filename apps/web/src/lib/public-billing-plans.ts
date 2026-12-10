import "server-only";

import type { BillingPlan } from "@/lib/api/account";

import { isPublicPlan } from "./billing-plan-contract";

/** Public catalog: no cookies, no stale prices, no invented fallback on failure. */
export async function getPublicBillingPlans(): Promise<BillingPlan[] | null> {
  const base = (process.env.INTERNAL_API_URL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/+$/, "");
  try {
    const response = await fetch(`${base}/api/billing/plans`, {
      cache: "no-store",
      signal: AbortSignal.timeout(8_000),
    });
    if (!response.ok) return null;
    const plans: unknown = await response.json();
    if (!Array.isArray(plans) || plans.length === 0 || !plans.every(isPublicPlan)) return null;
    return plans;
  } catch {
    return null;
  }
}
