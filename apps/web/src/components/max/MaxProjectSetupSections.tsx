"use client";

import { type ReactNode, useEffect, useRef } from "react";
import Link from "./StudioProjectLink";
import { Check, PackageOpen, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import type { MaxContentItem, MaxProjectConfigPayload } from "@/lib/api/types";
import { MAX_BRIEF_LENGTH, MAX_FEATURES, MAX_FEATURE_INFO } from "@/lib/max-brief";
import { MaxDocumentReview } from "./MaxDocumentReview";
import { MaxContentItemFields } from "./MaxContentItemEditor";
import { newMaxContentItem } from "@/lib/max-catalog";

export type SetupSection = "details" | "content" | "owner" | "policies";

const MAX_CONTENT_ITEMS = 100;

const CHECKS = [
  { key: "has_sales", label: "Продажи или оплата", description: "Условия заказа, цены, отмены и возврата." },
  { key: "has_user_content", label: "Пользовательский контент", description: "Правила публикаций, жалоб и модерации." },
  { key: "marketing_notifications", label: "Маркетинговые уведомления", description: "Явное согласие на рассылку и возможность отписаться." },
] as const;

function Group({ title, children, description }: { title: string; children: ReactNode; description?: string }) {
  return <fieldset className="max-setup-group">
    <legend>{title}</legend>
    {description && <p className="max-setup-group-note">{description}</p>}
    <div className="max-setup-grid">{children}</div>
  </fieldset>;
}

function Intro({ title, children, publication = false }: { title: string; children: ReactNode; publication?: boolean }) {
  return <div className="max-setup-intro"><span className="max-setup-purpose" data-publication={publication}>{publication ? "Есть обязательные пункты для публикации" : "Можно заполнить позже"}</span><h3>{title}</h3><p>{children}</p></div>;
}

export function MaxProjectSetupSections({ section, projectId, current, modular = false, showCatalogLink, privacyEditor, onChange }: {
  section: SetupSection;
  projectId: string;
  current: MaxProjectConfigPayload;
  modular?: boolean;
  showCatalogLink?: boolean;
  privacyEditor?: ReactNode;
  onChange: (value: MaxProjectConfigPayload) => void;
}) {
  const contentList = useRef<HTMLDivElement>(null);
  const pendingContentFocus = useRef<string | null>(null);
  const summaryLength = Array.from(current.summary.trim()).length;
  // Функции, введённые раньше руками или агентом, словарю не принадлежат —
  // показываем их отдельной строкой, а не теряем при переключении карточек.
  const extraFeatures = current.features.filter(
    feature => !(MAX_FEATURES as readonly string[]).includes(feature),
  );
  const updateContent = (index: number, patch: Partial<MaxContentItem>) => {
    const content = [...current.content];
    content[index] = { ...content[index], ...patch };
    onChange({ ...current, content });
  };

  useEffect(() => {
    if (section !== "content") {
      pendingContentFocus.current = null;
      return;
    }
    const itemId = pendingContentFocus.current;
    if (!itemId) return;
    const fieldset = [...(contentList.current?.querySelectorAll<HTMLFieldSetElement>("[data-content-item-id]") ?? [])]
      .find(element => element.dataset.contentItemId === itemId);
    if (!fieldset) return;
    pendingContentFocus.current = null;
    fieldset.scrollIntoView?.({ behavior: "auto", block: "start", inline: "nearest" });
    fieldset.querySelector<HTMLInputElement>("input")?.focus({ preventScroll: true });
  }, [current.content, section]);

  function addContentItem() {
    if (current.content.length >= MAX_CONTENT_ITEMS) return;
    const item = newMaxContentItem();
    pendingContentFocus.current = item.id;
    onChange({ ...current, content: [item, ...current.content] });
  }

  if (modular && section === "details") return <section className="max-setup-section">
    <Group title="Данные для документов">
      <div className="max-setup-field">
        <Label htmlFor="module-document-name">Название приложения</Label>
        <Input id="module-document-name" value={current.app_name} maxLength={100}
          onChange={event => onChange({ ...current, app_name: event.target.value })} />
      </div>
      <div className="max-setup-field max-setup-wide">
        <Label htmlFor="module-document-description">Описание для пользователей</Label>
        <textarea id="module-document-description" rows={4} value={current.summary}
          onChange={event => onChange({ ...current, summary: event.target.value })} />
      </div>
    </Group>
  </section>;
  if (section === "details") return <section className="max-setup-section">
    <Intro title="Описание и оформление">Здесь сохранена идея приложения. Название и описание обновятся после сохранения там, где экраны уже используют данные Yleum. Чтобы поменять дизайн, кнопки или сценарии, выберите «Изменить экраны с ИИ».</Intro>
    <Group title="О приложении">
      <div className="max-setup-field">
        <Label htmlFor="max-config-name">Название</Label>
        <Input id="max-config-name" value={current.app_name} maxLength={100} aria-describedby="max-config-name-hint" placeholder="Например, Кофе рядом"
          onChange={event => onChange({ ...current, app_name: event.target.value })} />
        <p id="max-config-name-hint" className="max-setup-hint">Название для посетителей на подключённых экранах.</p>
      </div>
      <div className="max-setup-field">
        <Label htmlFor="max-config-action">Главное действие</Label>
        <Input id="max-config-action" value={current.primary_action} maxLength={200} aria-describedby="max-config-action-hint" placeholder="Например, оформить заказ"
          onChange={event => onChange({ ...current, primary_action: event.target.value })} />
        <p id="max-config-action-hint" className="max-setup-hint">Что должен сделать посетитель. ИИ учтёт это при изменении экранов.</p>
      </div>
      <div className="max-setup-field max-setup-wide">
        <Label htmlFor="max-config-summary">Публичное описание</Label>
        <Textarea id="max-config-summary" value={current.summary} aria-describedby="max-config-summary-limit"
          aria-invalid={summaryLength > MAX_BRIEF_LENGTH} placeholder="Коротко расскажите посетителям о приложении"
          onChange={event => onChange({ ...current, summary: event.target.value })} />
        <p id="max-config-summary-limit" className="max-setup-hint" data-invalid={summaryLength > MAX_BRIEF_LENGTH}>
          Этот текст виден посетителям. Задание для ИИ пишите в чате.{' '}
          {summaryLength.toLocaleString("ru-RU")} / {MAX_BRIEF_LENGTH.toLocaleString("ru-RU")} символов
          {summaryLength > MAX_BRIEF_LENGTH && " · Сократите описание перед сохранением — текст не обрезан."}
        </p>
      </div>
      <div className="max-setup-field">
        <Label htmlFor="max-config-type">Тип приложения</Label>
        <select id="max-config-type" value={current.app_type} onChange={event => onChange({ ...current, app_type: event.target.value as MaxProjectConfigPayload["app_type"] })}>
          <option value="loyalty">Лояльность</option><option value="catalog">Каталог и заказы</option>
          <option value="booking">Запись и бронирование</option><option value="event">Событие</option>
          <option value="education">Обучение</option><option value="custom">Свой сценарий</option>
        </select>
      </div>
      <div className="max-setup-field">
        <Label htmlFor="max-config-audience">Аудитория</Label>
        <Input id="max-config-audience" value={current.audience} placeholder="Например, гости кофейни"
          onChange={event => onChange({ ...current, audience: event.target.value })} />
      </div>
      <div className="max-setup-field max-setup-wide">
        {/* В мастере создания функции выбираются карточками с пояснениями, а
            здесь была строка через запятую: один смысл двумя интерфейсами.
            Теперь тот же словарь и тот же способ выбора. */}
        <span className="max-content-label" id="max-config-features-label">Возможности приложения</span>
        <div className="max-setup-features" role="group" aria-labelledby="max-config-features-label">
          {MAX_FEATURES.map(feature => {
            const selected = current.features.includes(feature);
            return <button key={feature} type="button" aria-pressed={selected} className="max-setup-feature"
              onClick={() => onChange({
                ...current,
                features: selected
                  ? current.features.filter(item => item !== feature)
                  : [...current.features, feature].slice(0, 24),
              })}>
              <span className="max-setup-feature-check" aria-hidden="true">{selected && <Check className="h-3 w-3" />}</span>
              <span>
                <span className="max-setup-feature-label">{feature}</span>
                <span className="max-setup-feature-hint">{MAX_FEATURE_INFO[feature].summary}</span>
              </span>
            </button>;
          })}
        </div>
        {extraFeatures.length > 0 && (
          <p className="max-setup-hint">Добавлено вручную: {extraFeatures.join(", ")} — останется как есть.</p>
        )}
      </div>
    </Group>
    <Group title="Оформление" description="Цвета задают направление для ИИ. Остальные пожелания к оформлению напишите в чате. Чтобы изменить дизайн экранов, запустите отдельную доработку.">
      <div className="max-setup-field">
        <Label htmlFor="max-config-colors">Цвета бренда</Label>
        <Input id="max-config-colors" value={current.brand_colors} placeholder="Например: #1F6F4A, тёплый бежевый"
          onChange={event => onChange({ ...current, brand_colors: event.target.value })} />
      </div>
    </Group>
    {showCatalogLink && <Group title="Товары и услуги" description="Позиции, цены, фото и наличие редактируются в каталоге.">
      <div><Button asChild variant="outline"><Link href={`/max/${projectId}/catalog`}>Открыть каталог</Link></Button></div>
    </Group>}
  </section>;

  if (section === "content") {
    const shown = current.content.filter(item => item.active).length;
    const sections = [...new Set(current.content.map(item => item.category.trim()).filter(Boolean))];
    return <section className="max-setup-section">
      <div className="max-setup-content-heading">
        <Intro title="Каталог и контент">Товары, услуги, сеансы или уроки — то, что пользователь увидит списком и сможет открыть. Заполнять необязательно: без каталога приложение тоже работает.</Intro>
        <Button type="button" size="sm" className="max-setup-add" disabled={current.content.length >= MAX_CONTENT_ITEMS} onClick={addContentItem}>
          <Plus aria-hidden="true" className="h-4 w-4" />Добавить позицию
        </Button>
      </div>

      <ol className="max-content-steps">
        <li><span aria-hidden="true">1</span><span><b>«Сохранить изменения»</b> — обновить данные уже подключённого каталога. ИИ не запускается, баланс не расходуется.</span></li>
        <li><span aria-hidden="true">2</span><span><b>«Изменить экраны с ИИ»</b> — подключить каталог впервые или изменить экраны и функции. Это отдельное действие с расходом баланса.</span></li>
        <li><span aria-hidden="true">3</span><span>Когда каталог подключён, новые позиции и дальнейшие правки появляются в приложении после сохранения — <b>без новой сборки</b>.</span></li>
      </ol>

      {current.content.length === 0 ? <div className="max-setup-empty">
        <PackageOpen aria-hidden="true" />
        <h4>Пока нет позиций</h4>
        <p>Добавьте первый товар, услугу или урок: фото, название, раздел, цену, наличие и варианты. Если каталог не нужен, оставьте раздел пустым.</p>
      </div> : <div ref={contentList} className="max-setup-content-list">
        <p className="max-setup-hint">
          Позиций: {current.content.length} из {MAX_CONTENT_ITEMS} · показываем в приложении: {shown}
          {sections.length > 0 && ` · разделов: ${sections.length} (${sections.join(", ")})`}
        </p>
        {current.content.map((item, index) => <fieldset key={item.id} data-content-item-id={item.id} className="max-setup-content-item">
          <legend>{item.title.trim() || `Позиция ${index + 1}`}</legend>
          <div className="max-setup-item-toolbar">
            <button type="button" role="switch" aria-checked={item.active} aria-label={`Показывать элемент ${index + 1}`}
              className="max-setup-visibility" onClick={() => updateContent(index, { active: !item.active })}>
              <span className="max-setup-switch-track" aria-hidden="true"><span /></span>
              {item.active ? "Показан в приложении" : "Скрыт из приложения"}
            </button>
          </div>
          <MaxContentItemFields projectId={projectId} index={index} item={item}
            onPatch={patch => updateContent(index, patch)} />
        </fieldset>)}
      </div>}
      <p className="max-setup-footnote">Сохранение обновляет данные уже подключённого каталога. Если экраны ещё не поддерживают каталог, фото или разделы, добавьте эту возможность отдельной командой «Изменить экраны с ИИ».</p>
    </section>;
  }

  if (section === "owner") return <section className="max-setup-section">
    {modular ? <h2>Владелец и политика · необязательно</h2> : <Intro title="Документы приложения">Yleum не запрашивает реквизиты: бизнес за ботом проверяет сам MAX. Здесь только то, что увидят пользователи в документах и поддержке приложения — всё необязательно.</Intro>}
    {!modular && <p className="max-setup-notice">Сохранение этих полей не запускает ИИ и не расходует баланс.</p>}
    <Group title="Владелец в документах" description={modular ? "По умолчанию — название приложения." : "Как назвать владельца в политике и условиях приложения. Если оставить пустым, документы назовут само приложение."}>
      <div className="max-setup-field max-setup-wide">
        <Label htmlFor="max-legal-name">Название владельца для документов</Label>
        <Input id="max-legal-name" value={current.operator.legal_name} placeholder={current.app_name} onChange={event => onChange({ ...current, operator: { legal_name: event.target.value } })} />
      </div>
    </Group>
    <Group title="Политика конфиденциальности">
      <div className="max-setup-field max-setup-wide">
        <Label htmlFor="max-policy-url">Ссылка на свою политику конфиденциальности</Label>
        <Input id="max-policy-url" type="url" value={current.legal.policy_url} placeholder="https://example.ru/privacy" inputMode="url"
          onChange={event => onChange({ ...current, legal: { ...current.legal, policy_url: event.target.value } })} />
        <p className="max-setup-group-note">Если у компании уже есть политика — укажите её, и страница конфиденциальности приложения будет вести на неё.</p>
      </div>
      {!current.legal.policy_url.trim() && privacyEditor}
    </Group>
    <Group title="Связь с поддержкой" description="Укажите до публикации, куда пользователям писать с вопросами о приложении.">
      <div className="max-setup-field">
        <Label htmlFor="max-support-email">Email поддержки</Label>
        <Input id="max-support-email" type="email" value={current.support.email ?? ""} placeholder="support@example.ru"
          onChange={event => onChange({ ...current, support: { ...current.support, email: event.target.value || null } })} />
      </div>
      <div className="max-setup-field max-setup-wide">
        <Label htmlFor="max-support-response-time">Срок ответа поддержки</Label>
        <Input id="max-support-response-time" value={current.support.response_time} maxLength={120} placeholder="Ответим в течение 2 рабочих дней"
          onChange={event => onChange({ ...current, support: { ...current.support, response_time: event.target.value } })} />
      </div>
    </Group>
  </section>;

  const options = <>
      <div className="max-setup-policy-list max-setup-wide">{CHECKS.map(item => {
        const checked = Boolean(current.legal[item.key]);
        return <button key={item.key} type="button" aria-pressed={checked} className="max-setup-policy-option"
          onClick={() => onChange({ ...current, legal: { ...current.legal, [item.key]: !checked } })}>
          <span className="max-setup-choice" aria-hidden="true">{checked && <Check className="h-3.5 w-3.5" />}</span>
          <span className="max-setup-option-copy"><span>{item.label}</span><small>{item.description}</small></span>
          <span className="max-setup-choice-status" aria-hidden="true">{checked ? "Включено" : "Выключено"}</span>
        </button>;
      })}</div>
      <div className="max-setup-field">
        <Label htmlFor="max-age-rating">Возрастная маркировка</Label>
        <select id="max-age-rating" value={current.legal.age_rating} onChange={event => onChange({ ...current, legal: { ...current.legal, age_rating: event.target.value as MaxProjectConfigPayload["legal"]["age_rating"] } })}>
          {["0+", "6+", "12+", "16+", "18+"].map(rating => <option key={rating} value={rating}>{rating}</option>)}
        </select>
      </div>
  </>;
  const confirmation = (
      <label className="max-setup-consent max-setup-wide">
        <input type="checkbox" checked={current.legal.terms_accepted} onChange={event => onChange({ ...current, legal: { ...current.legal, terms_accepted: event.target.checked } })} />
        <span><span>Я проверил политику и условия приложения</span><small className="max-setup-required">Обязательно для публикации</small><small>Документы формируются из настроек. За их актуальность отвечает владелец.</small></span>
      </label>
  );
  const consent = (
      <label className="max-setup-consent max-setup-wide">
        <input type="checkbox" checked={current.legal.personal_data_consent} onChange={event => onChange({ ...current, legal: { ...current.legal, personal_data_consent: event.target.checked } })} />
        <span><span>Требуется согласие на обработку персональных данных</span><small>Если приложение получает имя, телефон, email, адрес или другие данные пользователя. {modular ? "Проверьте текст согласия и его показ в приложении." : "Чтобы добавить запрос согласия на экраны, откройте «Основное» и выберите «Изменить экраны с ИИ»."}</small></span>
      </label>
  );

  if (modular) return <section className="max-setup-section max-documents">
    <h2>Проверьте документы</h2>
    <MaxDocumentReview app={current} />
    {confirmation}
    <Group title="Разделы документов" description="Отметьте только то, что используете. Оплата, модерация и рассылки подключаются отдельно.">
      {options}
      {consent}
    </Group>
  </section>;

  return <section className="max-setup-section">
    <Intro title="Правила для пользователей" publication>Для публикации обязательно подтвердите документы приложения ниже. Продажи, контент, рассылки и согласие на обработку данных отмечайте только если они нужны вашему приложению — включать всё не нужно.</Intro>
    <Group title="Только если используется" description="Эти настройки добавляют разделы документов, но сами по себе не подключают оплату, модерацию или рассылки.">
      {options}
    </Group>
    <Group title="Подтверждение и согласия">
      {confirmation}
      {consent}
    </Group>
    <p className="max-setup-footnote">Автоматический комплект документов — основа. Проверьте его перед публикацией.</p>
  </section>;
}
