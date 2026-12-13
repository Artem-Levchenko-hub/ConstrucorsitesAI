import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { PublicPageShell } from "@/components/marketing/PublicPageShell";
import { LandingPricing } from "@/components/marketing/landing/LandingPricing";
import { getSession } from "@/lib/auth-mock";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { getPublicBillingPlans } from "@/lib/public-billing-plans";
import "@/components/marketing/landing.css";
import "@/components/marketing/module-landing.css";

export const metadata = {
  title: "Тарифы на мини-приложения для MAX",
  description: "Стоимость проектов и публикаций в Yleum, условия бесплатного запуска и платных подписок.",
};

export default async function PricingPage() {
  const [session, plans] = await Promise.all([getSession(), getPublicBillingPlans()]);
  const signedIn = !!session && !session.isAnon;
  const openCodeDemo = isMaxOpenCodeDemo();
  return (
    <PublicPageShell metricRoute="pricing"
      eyebrow="Подписка"
      title="Сколько стоит запуск в MAX"
      lead={openCodeDemo
        ? "Сравните лимиты проектов, генераций, правок и публикаций."
        : "Попробуйте на первых заказах и записях. В Pro и Business можно принимать больше клиентов и чаще менять оформление с ИИ."}
    >
      <LandingPricing plans={plans} signedIn={signedIn} openCodeDemo={openCodeDemo} standalone />
      <Link
        data-product-action={signedIn ? "open_plan_account" : "open_login"} href={signedIn ? "/billing/plan" : "/login?next=/billing/plan"}
        className="max-public-button max-public-button--primary"
      >
        Тарифы в аккаунте <ArrowRight size={18} aria-hidden="true" />
      </Link>
    </PublicPageShell>
  );
}
