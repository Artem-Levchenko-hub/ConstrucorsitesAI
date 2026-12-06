import type { ModuleViewProps } from "./actor";

type Role = ModuleViewProps["actor"]["role"];
type Query = ModuleViewProps["query"];

const labels = {
  catalog: { customer: "Каталог", staff: "Наличие", admin: "Каталог" },
  cart: { customer: "Корзина", staff: "Самовывоз", admin: "Самовывоз" },
  orders: { customer: "Заказы", staff: "Выдача заказов", admin: "Заказы" },
  booking: { customer: "Бронь", staff: "Записи", admin: "Расписание" },
  payments: { customer: "Оплата", staff: "Оплата", admin: "Платежи" },
  analytics: { customer: "Активность", staff: "Итоги работы", admin: "Статистика" },
  assistant: { customer: "Помощник", staff: "Помощник", admin: "Помощник" },
  forms: { customer: "Анкеты", staff: "Анкеты", admin: "Анкеты" },
  calculator: { customer: "Расчёт цены", staff: "Расчёты", admin: "Тарифы" },
  requests: { customer: "Мои заявки", staff: "Заявки", admin: "Заявки" },
  documents: { customer: "Документы", staff: "Документы", admin: "Документы" },
  resources: { customer: "Бронь ресурсов", staff: "Брони ресурсов", admin: "Ресурсы" },
  ai_tasks: { customer: "ИИ по анкете", staff: "ИИ по анкете", admin: "Настройка ИИ" },
  reminders: { customer: "Напоминания", staff: "Напоминания", admin: "Напоминания" },
} satisfies Record<string, Record<Role, string>>;

export type ModuleSection = keyof typeof labels;
export const moduleSectionIds = Object.keys(labels) as ModuleSection[];
export type Section = ModuleSection | "home" | "team";

export type Destination = { id: Section; label: string };

export const roleHome = { customer: "Главная", staff: "Моя смена", admin: "Сегодня" };

const order: Record<Role, readonly ModuleSection[]> = {
  customer: ["catalog", "booking", "cart", "orders", "payments", "assistant", "analytics"],
  staff: ["orders", "cart", "booking", "catalog", "payments", "analytics", "assistant"],
  admin: ["orders", "cart", "booking", "catalog", "payments", "analytics", "assistant"],
};
const addons: readonly ModuleSection[] = [
  "forms", "calculator", "requests", "documents", "resources", "ai_tasks", "reminders",
];

export function appNavigation(installed: readonly string[], role: Role, cafe: boolean): Destination[] {
  return [
    { id: "home", label: roleHome[role] },
    ...[...order[role], ...addons].filter(id => installed.includes(id) &&
      !(id === "cart" && role !== "customer" && installed.includes("orders")))
      .map(id => ({
        id,
        label: id === "catalog" && cafe && role !== "staff" ? "Меню" : labels[id][role],
      })),
    ...(role === "admin" ? [{ id: "team", label: "Команда" } as const] : []),
  ];
}

export function activeSection(query: Query, destinations: readonly Destination[]): Section {
  const requested = destinations.find(({ id }) => id === query.section);
  if (requested) return requested.id;
  // Keep old action redirects and bookmarks with a status or a catalog cursor working.
  return destinations.find(({ id }) => {
    if (id === "home") return false;
    if (id === "catalog") return typeof query.catalog === "string" || typeof query.after === "string";
    return typeof query[id === "payments" ? "payment" : id] === "string";
  })?.id ?? "home";
}

export function sectionHref(section: Section, values?: Record<string, string>, anchor?: string) {
  const params = new URLSearchParams(values);
  if (section !== "home") params.set("section", section);
  return `/${params.size ? `?${params}` : ""}${anchor ? `#${anchor}` : ""}`;
}
