// The standalone app and the builder ship independently. The parity test
// keeps their search vocabulary and matching behaviour in sync.
const terms: Record<string, string> = {
  home: "главная начало сегодня",
  catalog: "каталог меню товары услуги ассортимент наличие цены",
  cart: "корзина покупки оформить заказ",
  orders: "заказы история выдача статус повторить покупку",
  booking: "запись записаться приём забронировать бронь бронирование столик расписание время визит перенести отменить",
  payments: "оплата оплатить платежи счета история оплаты",
  analytics: "статистика аналитика выручка продажи отчёт показатели",
  assistant: "помощник чат вопрос ии диалог",
  forms: "анкеты формы заполнить ответы",
  calculator: "стоимость посчитать расчёт рассчитать цена тариф смета",
  requests: "заявки статус обращения",
  documents: "документы pdf пдф скачать смета файл",
  resources: "аренда прокат забронировать даты возврат оборудование",
  ai_tasks: "ии результат по ответам анкеты",
  reminders: "уведомления напоминания сообщения подписка",
  team: "команда сотрудники персонал доступ права",
};

function normalize(text: string) {
  return text.toLowerCase().replaceAll("ё", "е").trim();
}

export function matchesSection(id: string, label: string, query: string) {
  const text = normalize(label + " " + (terms[id] ?? ""));
  return normalize(query).split(/\s+/).every(word => text.includes(word));
}
