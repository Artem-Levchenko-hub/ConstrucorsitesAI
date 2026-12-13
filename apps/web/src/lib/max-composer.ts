export const composerRoles = ["customer", "staff", "admin"] as const;
export const moduleInterfaceBriefLimit = 1200;
const moduleInterfaceBriefKey = (projectId: string) => `yleum:module-interface-brief:${projectId}`;

export function readModuleInterfaceBrief(projectId: string): string {
  try {
    return (window.sessionStorage.getItem(moduleInterfaceBriefKey(projectId)) ?? "").slice(0, moduleInterfaceBriefLimit);
  } catch {
    return "";
  }
}

export function saveModuleInterfaceBrief(projectId: string, brief: string): void {
  const key = moduleInterfaceBriefKey(projectId);
  try {
    if (brief.trim()) window.sessionStorage.setItem(key, brief.slice(0, moduleInterfaceBriefLimit));
    else window.sessionStorage.removeItem(key);
  } catch { /* The editor also works with a brief entered in the current page. */ }
}
export type ComposerRole = (typeof composerRoles)[number];

export type ModuleId = "catalog" | "cart" | "orders" | "booking" | "payments" | "analytics" | "assistant"
  | "forms" | "calculator" | "requests" | "documents" | "resources" | "ai_tasks" | "reminders";
export type IntegrationId = "max-notifications" | "yookassa" | "moysklad" | "iiko";
export type PresetId = "retail" | "beauty" | "cafe";

type ModuleDefinition = {
  id: ModuleId;
  name: string;
  summary: string;
  addon?: true;
  requires: readonly ModuleId[];
  views: Record<ComposerRole, string>;
};

export const modules: readonly ModuleDefinition[] = [
  { id: "catalog", name: "Каталог", summary: "Товары, услуги, варианты и наличие", requires: [],
    views: { customer: "Каталог", staff: "Наличие", admin: "Товары и услуги" } },
  { id: "cart", name: "Корзина", summary: "Количество, итог и оформление заказа", requires: ["catalog"],
    views: { customer: "Корзина", staff: "Новые заказы", admin: "Правила заказа" } },
  { id: "orders", name: "История заказов", summary: "Заказы, выдача и статусы", requires: ["cart"],
    views: { customer: "Мои заказы", staff: "Выдача заказов", admin: "Журнал заказов" } },
  { id: "booking", name: "Бронирование", summary: "Расписание, запись и отмена", requires: [],
    views: { customer: "Запись", staff: "Моя смена", admin: "Расписание" } },
  { id: "payments", name: "Оплата", summary: "Сумма, способ оплаты и состояние платежа", requires: [],
    views: { customer: "Оплата", staff: "Статусы оплаты", admin: "Журнал платежей" } },
  { id: "analytics", name: "Статистика", summary: "Выручка, нагрузка и повторные заказы", requires: [],
    views: { customer: "Моя активность", staff: "Итоги смены", admin: "Показатели бизнеса" } },
  { id: "assistant", name: "ИИ-агент", summary: "Чат с ролью бизнеса и ключом его провайдера", requires: [],
    views: { customer: "Чат с помощником", staff: "Проверка помощника", admin: "Роль и провайдер" } },
  { id: "forms", name: "Анкеты", summary: "Вопросы, условия показа и сохранение ответов", addon: true, requires: [],
    views: { customer: "Анкеты", staff: "Анкеты", admin: "Настройка анкет" } },
  { id: "calculator", name: "Расчёт цены", summary: "Тариф за единицу, допуслуги и итог по ответам", addon: true, requires: ["forms"],
    views: { customer: "Расчёт цены", staff: "Расчёты", admin: "Настройка тарифов" } },
  { id: "requests", name: "Заявки", summary: "Отправка анкеты владельцу, сумма и статус", addon: true, requires: ["forms"],
    views: { customer: "Мои заявки", staff: "Заявки", admin: "Управление заявками" } },
  { id: "documents", name: "PDF", summary: "Скачивание смет и сохранённых ответов", addon: true, requires: ["forms"],
    views: { customer: "Документы", staff: "Документы", admin: "Документы" } },
  { id: "resources", name: "Бронь ресурсов", summary: "Прокат оборудования и помещений на даты с учётом наличия", addon: true, requires: [],
    views: { customer: "Бронь ресурсов", staff: "Брони ресурсов", admin: "Ресурсы и брони" } },
  { id: "ai_tasks", name: "ИИ по анкете", summary: "Задача для ИИ и сохранение результата", addon: true, requires: ["forms", "assistant"],
    views: { customer: "ИИ по анкете", staff: "ИИ по анкете", admin: "Настройка ИИ-задачи" } },
  { id: "reminders", name: "Напоминания", summary: "Бот сам напомнит о визите или возврате аренды", addon: true, requires: [],
    views: { customer: "Напоминания", staff: "Напоминания", admin: "Настройка напоминаний" } },
];

export const addonModuleIds = modules.filter(module => module.addon).map(module => module.id);

type IntegrationDefinition = {
  id: IntegrationId;
  name: string;
  summary: string;
  requires: readonly ModuleId[];
};

export const integrations: readonly IntegrationDefinition[] = [
  { id: "max-notifications", name: "Уведомления MAX", summary: "Клиент может запросить статус заказа или записи в чате", requires: [] },
  { id: "yookassa", name: "ЮKassa", summary: "Онлайн-оплата заказов и записей", requires: ["payments"] },
  { id: "moysklad", name: "МойСклад", summary: "Импорт товаров в каталог", requires: ["catalog"] },
  { id: "iiko", name: "iiko", summary: "Импорт меню в каталог", requires: ["catalog"] },
];

export const availableIntegrations = integrations.filter(({ id }) => id === "max-notifications" || id === "yookassa");

type PresetDefinition = { id: PresetId; name: string; summary: string; recommended: readonly ModuleId[] };

export const presets: readonly [PresetDefinition, ...PresetDefinition[]] = [
  { id: "retail", name: "Магазин", summary: "Продажи и самовывоз", recommended: ["catalog", "cart", "orders", "payments", "analytics"] },
  { id: "beauty", name: "Бьюти", summary: "Услуги и запись", recommended: ["catalog", "booking", "analytics"] },
  { id: "cafe", name: "Кафе и рестораны", summary: "Меню, выдача и столики", recommended: ["catalog", "cart", "orders", "booking", "payments", "analytics"] },
];

export type ComposerSelection = { preset: PresetId; modules: ModuleId[]; integrations: IntegrationId[] };

export function selectionForPreset(preset: PresetDefinition): ComposerSelection {
  return { preset: preset.id, modules: [...preset.recommended], integrations: [] };
}

export function resolveModules(ids: readonly ModuleId[], selectedIntegrations: readonly IntegrationDefinition[] = []) {
  const enabled = new Set(ids);
  const requiredBy = new Map<ModuleId, Set<string>>();

  function requireModules(ids: readonly ModuleId[], name: string) {
    for (const id of ids) {
      enabled.add(id);
      const dependents = requiredBy.get(id) ?? new Set<string>();
      dependents.add(name);
      requiredBy.set(id, dependents);
    }
  }

  for (const integration of selectedIntegrations) requireModules(integration.requires, integration.name);
  let size = 0;
  while (size !== enabled.size) {
    size = enabled.size;
    for (const definition of modules) {
      if (enabled.has(definition.id)) requireModules(definition.requires, definition.name);
    }
  }

  return { enabled, requiredBy, selectedModules: modules.filter(entry => enabled.has(entry.id)) };
}

export function compileComposition(selection: ComposerSelection) {
  const selectedIntegrations = integrations.filter(entry => selection.integrations.includes(entry.id));
  const { enabled, requiredBy, selectedModules } = resolveModules(selection.modules, selectedIntegrations);
  const warnings = [];
  if (enabled.has("payments") && !enabled.has("cart") && !enabled.has("booking")) {
    warnings.push("Для оплаты добавьте корзину или бронирование.");
  }
  const hasReservations = enabled.has("booking") || enabled.has("resources");
  if (selection.integrations.includes("max-notifications") && !enabled.has("cart") && !hasReservations) {
    warnings.push("Для уведомлений добавьте корзину или бронирование.");
  }
  if (enabled.has("reminders") && !hasReservations) warnings.push("Для напоминаний добавьте запись или бронь ресурсов.");
  if (enabled.has("reminders") && !selection.integrations.includes("max-notifications")) {
    warnings.push("Для напоминаний добавьте уведомления MAX.");
  }
  return { selectedModules, selectedIntegrations, requiredBy, warnings };
}

export function restoreComposition(raw: string | null): ComposerSelection | null {
  if (raw === null) return null;
  try {
    const saved: unknown = JSON.parse(raw);
    if (!saved || typeof saved !== "object" || !("preset" in saved)) return null;
    const preset = presets.find(entry => entry.id === saved.preset);
    if (!preset || !("modules" in saved) || !("integrations" in saved)) return null;
    if (!Array.isArray(saved.modules) || !Array.isArray(saved.integrations)) return null;
    const moduleIds: unknown[] = saved.modules;
    const integrationIds: unknown[] = saved.integrations;
    return {
      preset: preset.id,
      modules: modules.filter(entry => moduleIds.includes(entry.id)).map(entry => entry.id),
      integrations: integrations.filter(entry => integrationIds.includes(entry.id)).map(entry => entry.id),
    };
  } catch {
    return null;
  }
}
