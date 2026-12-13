import type { Metadata } from "next";
import { cache } from "react";

import { getSession } from "@/lib/auth-mock";
import { isMaxOpenCodeDemo } from "@/lib/max-demo-mode";
import { getPublicBillingPlans } from "@/lib/public-billing-plans";

import { MaxAgentLanding } from "./MaxAgentLanding";
import { YleumLanding } from "./YleumLanding";

const getRequestTime = cache(Date.now);

export function yleumLandingMetadata(): Metadata {
  return {
    title: "Yleum — конструктор мини-приложений для MAX",
    description: isMaxOpenCodeDemo()
      ? "Опишите свою идею. Yleum создаст мини-приложение для MAX, которое можно проверить и изменить в редакторе."
      : "Соберите приложение для салона, кафе или магазина из готовых модулей. Онлайн-запись, каталог и заказы в MAX. Отдельные экраны для клиента, сотрудника и администратора.",
  };
}

export async function YleumLandingPage() {
  const [plans, session] = await Promise.all([getPublicBillingPlans(), getSession()]);
  const signedIn = !!session && !session.isAnon;
  return isMaxOpenCodeDemo()
    ? <MaxAgentLanding plans={plans} signedIn={signedIn} guest={session?.isAnon} now={getRequestTime()} />
    : <YleumLanding plans={plans} signedIn={signedIn} />;
}
