"use client";

import { useState } from "react";
import { type BuilderStage, type FunnelStage, type Metric, type ProductMetrics } from "@/lib/api/product-metrics";
import type { MetricRoute, metricTargets } from "@/lib/product-metrics";
import s from "./metrics.module.css";

const number = new Intl.NumberFormat("ru-RU");
const dates = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", timeZone: "UTC" });
const fullDates = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" });
const metricLabels: Record<Metric, string> = { sessions: "Сеансы", views: "Просмотры", clicks: "Нажатия", registrations: "Регистрации" };
const stageLabels: Record<FunnelStage, string> = {
  landing_view: "Посетили лендинг", signup_open: "Открыли регистрацию", signup_submit: "Отправили форму",
};
const builderStages: Record<BuilderStage, string> = {
  builder_open: "Открыли конструктор", create_project: "Нажали «Создать»",
  preview_open: "Выбрали предпросмотр", publish_request: "Нажали «Опубликовать»",
};
const sourceLabels: Record<string, string> = {
  email: "Электронная почта", vk: "VK", yandex: "Яндекс", guest_upgrade: "Из гостевого аккаунта",
};
type KnownTarget = (typeof metricTargets)[MetricRoute][number] | "other_button" | "other_link" | "other_form" | "other_choice" | "expand_section";
const routes: Readonly<Record<string, string>> = {
  landing: "Главная", pricing: "Тарифы", register: "Регистрация", login: "Вход", oauth_complete: "Завершение входа",
  projects: "Все проекты", builder: "Конструктор", project: "Проект", management: "Управление", publish: "Публикация",
  billing: "Оплата", account: "Аккаунт", help: "Помощь", company: "О компании", onboarding: "Начало работы",
} satisfies Record<MetricRoute, string>;
const actions: Readonly<Record<string, string>> = {
  section_examples: "Перейти к примерам для бизнеса",
  section_modules: "Перейти к модулям",
  section_design: "Перейти к ИИ-дизайну",
  section_launch: "Перейти к этапам запуска",
  section_faq: "Перейти к вопросам",
  section_prices: "Перейти к ценам на лендинге",
  skip_to_content: "Перейти к содержимому",
  landing_home: "Перейти на главную",
  open_projects: "Открыть список приложений",
  open_changelog: "Открыть список изменений",
  open_contacts: "Открыть контакты",
  open_requisites: "Открыть реквизиты",
  open_security: "Открыть страницу безопасности",
  open_terms: "Открыть условия",
  open_offer: "Открыть оферту",
  open_privacy: "Открыть политику",
  open_refunds: "Открыть условия возврата",
  open_quickstart: "Открыть быстрый старт",
  example_beauty: "Посмотреть пример салона",
  example_cafe: "Посмотреть пример кафе",
  example_retail: "Посмотреть пример магазина",
  tour_prev: "Предыдущий экран примера записи",
  tour_next: "Следующий экран примера записи",
  signup_hero: "Начать регистрацию в первом блоке",
  signup_final: "Начать регистрацию в конце страницы",
  builder_hero: "Открыть конструктор в первом блоке",
  builder_final: "Открыть конструктор в конце страницы",
  renewal_disable: "Отключить автопродление",
  renewal_enable: "Включить автопродление",
  manage_subscription: "Перейти к действующей подписке",
  test_payment_select: "Выбрать проверочную оплату",
  checkout_start: "Перейти к оплате",
  checkout_resume: "Продолжить незавершённую оплату",
  checkout_provider: "Продолжить оплату у провайдера",
  checkout_refresh: "Проверить состояние оплаты",
  open_transactions: "Открыть операции",
  open_plan_account: "Перейти к тарифам в аккаунте",
  plan_free: "Выбрать тариф Free",
  plan_pro: "Выбрать тариф Pro",
  plan_business: "Выбрать тариф Business",
  faq_open_free: "Раскрыть ответ о бесплатном тарифе",
  faq_close_free: "Свернуть ответ о бесплатном тарифе",
  faq_open_max: "Раскрыть ответ о боте MAX",
  faq_close_max: "Свернуть ответ о боте MAX",
  faq_open_team: "Раскрыть ответ о сотрудниках",
  faq_close_team: "Свернуть ответ о сотрудниках",
  faq_open_payments: "Раскрыть ответ о приёме платежей",
  faq_close_payments: "Свернуть ответ о приёме платежей",
  faq_open_change: "Раскрыть ответ об обновлении приложения",
  faq_close_change: "Свернуть ответ об обновлении приложения",
  faq_open_custom: "Раскрыть ответ о возможностях ИИ",
  faq_close_custom: "Свернуть ответ о возможностях ИИ",
  start_builder: "Начать сборку", open_signup: "Открыть регистрацию", open_pricing: "Посмотреть тарифы",
  open_login: "Перейти ко входу", choose_plan: "Выбрать тариф", submit_signup: "Отправить регистрацию",
  start_vk: "Продолжить с VK", start_yandex: "Продолжить с Яндексом", submit_login: "Отправить форму входа",
  open_preview: "Посмотреть приложение", open_management: "Открыть управление", open_publish: "Открыть публикацию",
  publish_project: "Опубликовать", edit_design: "Изменить оформление", open_project: "Открыть проект",
  next_step: "Следующий шаг", previous_step: "Предыдущий шаг", select_preset: "Выбрать пресет",
  select_module: "Выбрать модуль", create_project: "Создать проект", open_billing: "Перейти к оплате",
  other_button: "Другая кнопка", other_link: "Другая ссылка", other_form: "Другая форма",
  other_choice: "Другой вариант", expand_section: "Раскрыть раздел", view_example: "Посмотреть пример",
  open_appearance: "Открыть оформление", open_modules: "Открыть модули", open_documents: "Открыть документы",
  open_bot: "Открыть подключение бота", save_settings: "Сохранить настройки", prepare_design: "Подготовить дизайн",
  apply_design: "Применить дизайн", apply_update: "Применить обновление", cancel_update: "Отменить обновление",
  stage_basics: "Шаг «Основное»", stage_modules: "Шаг «Модули»", stage_addons: "Шаг «Дополнения»",
  stage_appearance: "Шаг «Оформление»", stage_preview: "Шаг «Предпросмотр»",
  preset_retail: "Пресет магазина", preset_beauty: "Пресет услуг", preset_cafe: "Пресет кафе",
  module_catalog: "Модуль каталога", module_cart: "Модуль корзины", module_orders: "Модуль заказов",
  module_booking: "Модуль записи", module_payments: "Модуль оплаты", module_analytics: "Модуль статистики",
  module_assistant: "Модуль ИИ-помощника", module_forms: "Модуль анкет", module_calculator: "Модуль расчёта цены",
  module_requests: "Модуль заявок", module_documents: "Модуль документов", module_resources: "Модуль ресурсов",
  module_ai_tasks: "Модуль ИИ-задач", module_reminders: "Модуль напоминаний",
  integration_max_notifications: "Уведомления MAX", integration_yookassa: "Интеграция ЮKassa",
  integration_moysklad: "Интеграция МойСклад", integration_iiko: "Интеграция iiko",
  choose_palette: "Выбрать палитру", choose_typography: "Выбрать шрифт", open_help: "Открыть помощь", open_company: "Открыть раздел о компании",
} satisfies Record<KnownTarget, string>;
const formatDate = (date: string, full = false) => (full ? fullDates : dates).format(new Date(date));
const fmt = (n: number) => number.format(n);

function Plot({ rows, metric }: { rows: ProductMetrics["daily"]; metric: Metric }) {
  const max = rows.reduce((v, row) => Math.max(v, row[metric]), 0);
  if (!rows.length || !max) return <p className={s.empty}>За этот период значений нет.</p>;
  return <figure className={s.plot}>
    <div className={s.plotArea} role="img" aria-label={metricLabels[metric] + " по дням. Максимум за день — " + fmt(max) + ". Точные числа доступны в таблице."}>
      <div className={s.scale} aria-hidden="true"><span>{fmt(max)}</span><span>0</span></div>
      <div className={s.bars} aria-hidden="true">{rows.map(row =>
        <div key={row.date} className={s.column} title={formatDate(row.date) + " · " + fmt(row[metric])}>
          <div className={s.bar} style={{ height: (100 * row[metric] / max) + "%" }}/>
        </div>)}</div>
    </div>
    <figcaption className={s.axis}><span>{formatDate(rows[0].date)}</span>{rows.length > 1 && <span>{formatDate(rows[rows.length - 1].date)}</span>}</figcaption>
    <details className={s.dataDetails}><summary>Данные по дням</summary>
      <div className={s.chartTable}><table><caption className={s.srOnly}>{metricLabels[metric]} по дням UTC</caption>
        <thead><tr><th scope="col">Дата (UTC)</th><th scope="col">{metricLabels[metric]}</th></tr></thead>
        <tbody>{rows.map(row => <tr key={row.date}><td>{formatDate(row.date, true)}</td><td>{fmt(row[metric])}</td></tr>)}</tbody>
      </table></div></details>
  </figure>;
}

export function MetricsChart({ data }: { data: ProductMetrics }) {
  const [metric, setMetric] = useState<Metric>("sessions");
  return <section className={s.chart} aria-labelledby="metrics-chart"><div className={s.sectionHead}>
    <h2 id="metrics-chart">Динамика</h2><span>По дням · UTC</span>
  </div><div className={s.metrics} role="group" aria-label="Показатель графика">
    {(Object.keys(metricLabels) as Metric[]).map(key => <button key={key} aria-pressed={metric === key} onClick={() => setMetric(key)}>
      <span>{metricLabels[key]}</span><strong>{fmt(data.totals[key])}</strong>
    </button>)}</div><Plot rows={data.daily} metric={metric}/>
  </section>;
}

function Rankings({ title, heads, rows, empty }: { title: string; heads: string[]; rows: (string | number)[][]; empty: string }) {
  return <section className={s.panel}><h2>{title}</h2>
    {rows.length ? <table className={s.table}><caption className={s.srOnly}>{title}</caption>
      <thead><tr>{heads.map((h, i) => <th key={h} scope="col" data-numeric={typeof rows[0][i] === "number" || undefined}>{h}</th>)}</tr></thead>
      <tbody>{rows.map(row => <tr key={JSON.stringify(row)}>{row.map((cell, index) =>
        <td key={index} data-numeric={typeof cell === "number" || undefined}>{typeof cell === "number" ? fmt(cell) : cell}</td>)}</tr>)}</tbody>
    </table> : <p className={s.empty}>{empty}</p>}
  </section>;
}

function Journey({ data }: { data: ProductMetrics }) {
  const [builder, setBuilder] = useState(false);
  const labels = builder ? builderStages : stageLabels;
  const counts = builder ? data.builder_funnel : data.funnel;
  const stages = Object.entries(labels).map(([stage, label]) => ({
    label, count: counts.find(row => row.stage === stage)?.sessions,
  }));
  const entry = stages[0].count;
  return <section className={s.panel}><h2>Путь пользователя</h2>
      <div className={s.journeys} role="group" aria-label="Выбор воронки">
        <button aria-pressed={!builder} onClick={() => setBuilder(false)}>Регистрация</button>
        <button aria-pressed={builder} onClick={() => setBuilder(true)}>Сборка</button>
      </div>
      <p>{builder ? "Сеансы с последовательными действиями в конструкторе. Последний шаг фиксирует нажатие кнопки публикации." : "Сеансы, в которых шаги регистрации выполнены по порядку."}</p>
      <ol className={s.funnel}>{stages.map((stage, i) => <li key={stage.label}><div><span className={s.step}>{i + 1}</span>
        <span>{stage.label}</span><strong>{stage.count === undefined ? "—" : fmt(stage.count)}</strong></div>
        <div className={s.track} aria-hidden="true"><i style={{width: (entry && stage.count ? Math.min(100, 100 * stage.count / entry) : 0) + "%"}}/></div></li>)}</ol>
    </section>;
}

// Totals here are derived from the same click rows as the per-control table.
// No synthetic event is emitted for a group, and historical unsplit rows stay visible.
const groups = [
  { label: "Выбор тарифа", keys: ["choose_plan", "plan_free", "plan_pro", "plan_business"] },
  { label: "Примеры для бизнеса", keys: ["view_example", "example_beauty", "example_cafe", "example_retail"], landing: true },
  { label: "Переход к регистрации с лендинга", keys: ["open_signup", "signup_hero", "signup_final"], landing: true },
  { label: "Переход в конструктор с лендинга", keys: ["start_builder", "builder_hero", "builder_final"], landing: true },
  { label: "Просмотр тарифов с лендинга", keys: ["open_pricing", "section_prices"], landing: true },
  { label: "Руководство и быстрый старт", keys: ["open_help", "open_quickstart"], landing: true },
];

export function Breakdown({ data }: { data: ProductMetrics }) {
  const grouped = groups.map(group => [group.label, data.actions.reduce((total, row) =>
    total + ((!group.landing || row.route === "landing") && group.keys.includes(row.target) ? row.clicks : 0), 0)] as const)
    .filter(([, clicks]) => clicks > 0).map(([label, clicks]) => [label, clicks]);
  return <>
    <div className={s.columns}><Journey data={data}/><section className={s.panel}><h2>Созданные аккаунты</h2><p>Успешные регистрации по данным сервера, включая посетителей без согласия на аналитику.</p>
      <div className={s.regTotal}><strong>{fmt(data.totals.registrations)}</strong><span>всего за период</span></div>
      {data.registration_sources.length ? <ul className={s.sources}>{data.registration_sources.map(row => <li key={row.source}>
        <span>{sourceLabels[row.source] ?? row.source}</span><strong>{fmt(row.registrations)}</strong></li>)}</ul> : <p className={s.empty}>Регистраций за период пока нет.</p>}
    </section></div>
    <div className={s.columns}><Rankings title="Страницы" heads={["Страница", "Просмотры", "Сеансы"]} rows={data.pages.map(row => [routes[row.route] ?? row.route, row.views, row.sessions])} empty="За этот период просмотров с согласием пока нет."/>
      <Rankings title="Действия" heads={["Действие", "Страница", "Нажатия"]} rows={data.actions.map(row => [actions[row.target] ?? row.target, routes[row.route] ?? row.route, row.clicks])} empty="За этот период нажатий с согласием пока нет."/></div>
    {grouped.length > 0 && <Rankings title="Сводка по действиям" heads={["Группа", "Нажатия"]} rows={grouped} empty=""/>}
    <footer className={s.note}>В сводке объединены прежние общие кнопки и новые подробные метки. Выбор тарифа означает нажатие. Оплата учитывается в биллинге.
      Посещения, нажатия и шаги воронки учитываются после согласия на аналитику. Один человек может начать несколько сеансов.
      {data.collection_started_at && <> Сбор ведётся с {formatDate(data.collection_started_at, true)} (UTC).</>}</footer>
  </>;
}
