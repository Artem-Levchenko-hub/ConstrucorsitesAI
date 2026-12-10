import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";

import { LandingPricing } from "@/components/marketing/landing/LandingPricing";
import type { BillingPlan } from "@/lib/api/account";

const plans: BillingPlan[] = [
  {
    id: "free-v4",
    code: "free",
    design_edits: { limit: 1, period: "lifetime" }, business_actions_lifetime: 10,
    version: 4,
    name: "Free",
    price_rub: "0.00",
    included_credit_rub: "0.0000",
    billing_interval: "month",
    entitlements: {
      max_projects: 1,
      static_publish_slots: 1,
      initial_generations_lifetime: 1,
      edits_lifetime: 1,
      team_seats: 1,
      always_on_slots: 0,
      integrations: true,
    },
  },
  {
    id: "pro-v5",
    code: "pro",
    design_edits: { limit: 10, period: "subscription" }, business_actions_lifetime: null,
    version: 5,
    name: "Pro",
    price_rub: "1.00",
    included_credit_rub: "0.0000",
    billing_interval: "month",
    entitlements: {
      max_projects: 3,
      static_publish_slots: 3,
      initial_generations_monthly: 2,
      edits_monthly: 25,
      team_seats: 1,
      always_on_slots: 1,
      integrations: true,
    },
  },
  {
    id: "business-v3",
    code: "business",
    design_edits: { limit: 50, period: "subscription" }, business_actions_lifetime: null,
    version: 3,
    name: "Business",
    price_rub: "6990.00",
    included_credit_rub: "0.0000",
    billing_interval: "month",
    entitlements: {
      max_projects: 10,
      static_publish_slots: 10,
      initial_generations_monthly: 5,
      edits_monthly: 50,
      team_seats: 5,
      always_on_slots: 1,
      integrations: true,
    },
  },
];

function render(catalog: BillingPlan[] | null, signedIn = false) {
  const host = document.createElement("div");
  host.innerHTML = renderToStaticMarkup(<LandingPricing plans={catalog} signedIn={signedIn} />);
  return host;
}

const text = (element: Element) => element.textContent?.replace(/\s+/g, " ") ?? "";

function expectUnavailable(catalog: BillingPlan[] | null) {
  const host = render(catalog);
  const status = host.querySelector('[role="status"]');
  expect(status).not.toBeNull();
  expect(status?.textContent ?? "").toContain("Не удалось загрузить тарифы");
  expect(host.querySelectorAll("article")).toHaveLength(0);
  expect(text(host)).not.toMatch(/₽|0,00|1,00|6 990/);
  expect(host.querySelector("a")?.getAttribute("href")).toBe("/login?next=/billing/plan");
}

it("shows all three supplied plans and their lifetime or monthly allowances without mutating their order", () => {
  const reversed = [...plans].reverse();
  const originalOrder = reversed.map((plan) => plan.code);
  const host = render(reversed);
  const cards = Array.from(host.querySelectorAll("article"));
  expect(cards).toHaveLength(3);
  expect(cards.map((card) => card.querySelector("h3")?.textContent)).toEqual([
    "Бесплатный",
    "Pro",
    "Business",
  ]);
  expect(cards.map((card) => card.getAttribute("oai-annotatable"))).toEqual([
    "Бесплатный",
    "Pro",
    "Business",
  ]);
  for (const card of cards) {
    const price = card.querySelector(".yl-price")!;
    expect(price.closest("[oai-annotatable]")).toBe(card);
    expect(card.closest("[oai-annotation-container]")).toBe(card.parentElement);
  }
  const expected = [
    ["0 ₽", "Проектов 1", "Опубликованных приложений 1", "Генераций за всё время 1", "Правок за всё время 1"],
    ["1 ₽", "Проектов 3", "Опубликованных приложений 3", "Генераций в месяц 2", "Правок в месяц 25"],
    ["6 990 ₽", "Проектов 10", "Опубликованных приложений 10", "Генераций в месяц 5", "Правок в месяц 50"],
  ];
  cards.forEach((card, index) => {
    const mainRows = Array.from(card.querySelectorAll("article > ul > li")).map(text);
    expect(mainRows).toContain(index === 0 ? "ИИ-правок дизайна за всё время 1" : `ИИ-правок дизайна в месяц ${index === 1 ? 10 : 50}`);
    expect(mainRows).toContain(`Заказов и записей суммарно ${index === 0 ? "10" : "Без лимита тарифа"}`);
    expected[index].forEach((value) => expect(text(card)).toContain(value));
    const rows = Array.from(card.querySelectorAll("li")).map(text);
    expect(rows).toContain("Интеграции Да");
    expect(text(card)).not.toMatch(/Постоянно работающих приложений|Мест в команде/);
    expect(card.querySelector("details")?.textContent).toContain("Генератор приложений");
  });
  expect(text(cards[0])).toContain("один раз на аккаунт");
  expect(text(cards[1])).toContain("после каждой успешной ежемесячной оплаты");
  expect(reversed.map((plan) => plan.code)).toEqual(originalOrder);
});

it("keeps changed prices and allowances associated with the plan that supplied them", () => {
  const changed = plans.map((plan) =>
    plan.code === "pro"
      ? {
          ...plan,
          price_rub: "4275.50",
          design_edits: { limit: 14, period: "subscription" as const },
          entitlements: {
            ...plan.entitlements,
            max_projects: 7,
            static_publish_slots: 6,
            initial_generations_monthly: 4,
            edits_monthly: 33,
          },
        }
      : plan,
  );
  const cards = Array.from(render(changed).querySelectorAll("article"));
  expect(cards).toHaveLength(3);
  expect(text(cards[1])).toContain("4 275,50 ₽");
  for (const value of [
    "ИИ-правок дизайна в месяц 14",
    "Проектов 7",
    "Опубликованных приложений 6",
    "Генераций в месяц 4",
    "Правок в месяц 33",
  ]) {
    expect(text(cards[1])).toContain(value);
    expect(text(cards[0])).not.toContain(value);
    expect(text(cards[2])).not.toContain(value);
  }
  expect(text(cards[2])).toContain("6 990 ₽");
});

it("gives each plan a direct choice and preserves the paid plan through login", () => {
  const host = render(plans);
  expect(text(host)).toContain("Бесплатный");
  expect(text(host)).not.toMatch(/\bFree\b|без карты|когда пойдут клиенты/i);
  expect(host.querySelector('a[href="/pricing"]')).toBeNull();
  const links = Array.from(host.querySelectorAll("a"));
  expect(links).toHaveLength(3);
  expect(links.every((link) => link.textContent?.trim() === "Выбрать тариф")).toBe(true);
  expect(links[0].getAttribute("href")).toBe("/max/register");
  expect(new URL(links[1].getAttribute("href")!, location.origin).searchParams.get("next")).toBe(
    "/billing/plan?plan=pro",
  );
  expect(new URL(links[2].getAttribute("href")!, location.origin).searchParams.get("next")).toBe(
    "/billing/plan?plan=business",
  );
  const memberLinks = Array.from(render(plans, true).querySelectorAll("article a"));
  expect(memberLinks.map((link) => link.getAttribute("href"))).toEqual([
    "/billing/plan?plan=free",
    "/billing/plan?plan=pro",
    "/billing/plan?plan=business",
  ]);
});

it("shows no invented prices when the complete unique catalog is unavailable", () => {
  for (const catalog of [null, [], plans.slice(0, 2), [plans[0], plans[0], plans[2]]]) {
    expectUnavailable(catalog);
  }
});

it("rejects malformed price or entitlement data instead of publishing partial terms", () => {
  const malformed = [
    { ...plans[1], design_edits: { limit: 10, period: "lifetime" } },
    { ...plans[1], business_actions_lifetime: undefined },
    { ...plans[1], price_rub: "NaN" },
    { ...plans[1], price_rub: "-1.00" },
    { ...plans[1], entitlements: { ...plans[1].entitlements, max_projects: "three" } },
    { ...plans[1], entitlements: { ...plans[1].entitlements, edits_monthly: -1 } },
    { ...plans[1], entitlements: null },
    null,
  ];
  for (const invalid of malformed) {
    expectUnavailable([plans[0], invalid, plans[2]] as BillingPlan[]);
  }
  const sparse = [...plans];
  delete sparse[1];
  expectUnavailable(sparse);
});
