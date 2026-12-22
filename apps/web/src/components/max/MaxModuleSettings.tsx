"use client";

import { useId, useState, type FormEvent, type CSSProperties, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link, { useStudioScope } from "./StudioProjectLink";
import { ArrowRight, Sparkles } from "lucide-react";
import { useMaxWorkspaceDraftGuard } from "./use-max-workspace-draft-guard";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import { getIntegrationCatalog, saveModuleReceiptSettings } from "@/lib/api/app-integrations";
import {
  getModuleAssistant, legacyThemeAxes, moduleThemeQuery, saveModuleAssistant, saveModuleTheme, suggestModuleTheme,
  type AssistantProfile, type AssistantSettings, type ModuleAppearanceCatalog, type ModuleTheme, type ModuleThemeState,
} from "@/lib/api/max-module-projects";
import { MaxModuleAppearanceLayout, MaxModuleAppearancePicker, useModuleAppearanceCatalog } from "./MaxModuleAppearancePicker";
import { DesignPrompt, MaxDesignSuggestion, useDesignSuggestion } from "./MaxDesignSuggestion";
import { moduleLink } from "@/lib/max-module-navigation";
import styles from "./max-module-composer.module.css";

function SettingOptions<T extends string | number>({ label, value, choices, onChange }: {
  label: string;
  value: T | undefined;
  choices: { value: T; label: string; style?: CSSProperties }[];
  onChange: (value: T) => void;
}) {
  const name = useId();
  return <fieldset className={styles.settingOptions}>
    <legend>{label}</legend>
    <div>{choices.map(choice => <label key={choice.value}>
      <input type="radio" name={name} checked={choice.value === value} onChange={() => onChange(choice.value)} />
      <span style={choice.style}>{choice.label}</span>
    </label>)}</div>
  </fieldset>;
}

type RenderThemePreview = (theme: ModuleTheme, catalog?: ModuleAppearanceCatalog) => ReactNode;

function legacyOnlyTheme({ accent, surface, radius, font }: ModuleTheme): ModuleTheme {
  return { accent, surface, radius, font };
}

function ThemeForm({ id, initial, renderPreview, updateHref, retrying, retry }: {
  id: string; initial: ModuleThemeState; renderPreview: RenderThemePreview; updateHref: string;
  retrying: boolean; retry: () => void;
}) {
  const client = useQueryClient();
  const [draft, setDraft] = useState<Pick<ModuleThemeState, "theme" | "version">>();
  const [brief, setBrief] = useState("");
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const theme = draft?.theme ?? initial.theme;
  const catalogStatus = initial.catalog_status ?? (initial.supports_catalog ? "supported" : "legacy");
  const supported = catalogStatus === "supported";
  const hasSelection = Boolean(theme.palette_id || theme.typography_id);
  const legacy = legacyThemeAxes(theme);
  const savedTheme = initial.theme;
  const savedPresetStyle = Boolean(savedTheme.palette_id || savedTheme.typography_id ||
    (savedTheme.legacy !== undefined && savedTheme.legacy !== "both"));
  const locked = savedPresetStyle && (catalogStatus === "unavailable" || catalogStatus === "needs_update");
  const catalog = useModuleAppearanceCatalog(supported || hasSelection);
  const editor = useDesignSuggestion(`theme:${id}`, id, (text, requestId) => suggestModuleTheme(id, text, requestId),
    suggestion => {
      change({ ...suggestion, palette_id: null, typography_id: null, legacy: "both" });
      setStatus("Предложение готово. Сохраните его, чтобы применить.");
    });
  const pending = saving || editor.pending;
  useMaxWorkspaceDraftGuard(Boolean(draft), pending);

  function change(patch: Partial<ModuleTheme>) {
    setDraft(current => {
      const next = { ...(current?.theme ?? initial.theme), ...patch };
      return { theme: supported ? next : legacyOnlyTheme(next), version: current?.version ?? initial.version };
    });
    setStatus("");
  }

  function changeManual(axis: "colors" | "font", patch: Partial<ModuleTheme>) {
    if (axis === "colors") change({ ...patch, palette_id: null, legacy: legacy.font ? "both" : "colors" });
    else change({ ...patch, typography_id: null, legacy: legacy.colors ? "both" : "font" });
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || pending || locked) return;
    setSaving(true);
    try {
      const saved = await saveModuleTheme(id, supported ? draft : { ...draft, theme: legacyOnlyTheme(draft.theme) });
      const { queryKey } = moduleThemeQuery(id);
      await client.cancelQueries({ queryKey });
      client.setQueryData<ModuleThemeState>(queryKey, current => ({ ...current, ...saved }));
      setDraft(undefined);
      setStatus("Оформление сохранено.");
    } catch (error) { setStatus(describeApiError(error)); }
    finally { setSaving(false); }
  }

  const manualSettings = <fieldset className={styles.appearanceManualFields} disabled={pending}>
    <legend className="sr-only">Ручные настройки оформления</legend>
    {supported && hasSelection &&
      <p>Изменение цвета или шрифта вручную сбрасывает соответствующий выбор из каталога.</p>}
    <div className={styles.formGrid}>
      <label>Акцент<input type="color" value={theme.accent}
        onChange={event => changeManual("colors", { accent: event.target.value })} /></label>
      <label>Фон карточек<input type="color" value={theme.surface}
        onChange={event => changeManual("colors", { surface: event.target.value })} /></label>
      <SettingOptions<ModuleTheme["radius"]> label="Скругление" value={theme.radius}
        choices={([4, 8, 12, 16, 20] as const).map(value => ({ value, label: value + " px", style: { borderRadius: value } }))}
        onChange={radius => change({ radius })} />
      <SettingOptions<ModuleTheme["font"]> label="Шрифт заголовков" value={legacy.font ? theme.font : undefined} choices={[
        { value: "system", label: "Системный", style: { fontFamily: "system-ui" } },
        { value: "sans", label: "Без засечек", style: { fontFamily: "sans-serif" } },
        { value: "serif", label: "С засечками", style: { fontFamily: "serif" } },
      ]} onChange={font => changeManual("font", { font })} />
    </div>
  </fieldset>;

  return <MaxModuleAppearanceLayout preview={renderPreview(theme, catalog.data)}>
    <Link href={moduleLink(id, "app", "interface")} className={styles.designChatLink}>
      <Sparkles aria-hidden="true" />
      <span>Доработать дизайн с ИИ<small>В чате можно изменить экраны, кнопки и иллюстрации.</small></span>
      <ArrowRight aria-hidden="true" />
    </Link>
    {supported ? <MaxModuleAppearancePicker catalog={catalog} selection={theme} disabled={pending} manual={legacy} choices={initial.catalog_choices}
      onChange={({ palette_id, typography_id }) => change({ palette_id, typography_id })} />
      : catalogStatus === "unavailable" ? <section className={styles.workPanel} aria-label="Доступность каталога">
        <p role="alert">Каталог оформления временно недоступен.</p>
        <Button type="button" variant="outline" disabled={retrying} onClick={retry}>Повторить проверку</Button>
      </section> : <section className={styles.workPanel} aria-label="Обновление оформления">
        <p>Обновите модули, чтобы открыть каталог палитр и шрифтов.</p>
        <Button type="button" variant="outline" asChild><Link href={updateHref}>К обновлению модулей</Link></Button>
      </section>}
    {!locked && <form className={styles.projectForm} data-product-action="save_settings" onSubmit={save}>
      {supported ? <details className={styles.appearanceManual}>
        <summary>Ручные настройки</summary>
        {manualSettings}
      </details> : <div className={styles.appearanceManual}>{manualSettings}</div>}
      <details className={styles.appearanceManual} open={!supported || undefined}>
        <summary>Подобрать цвета и шрифт с ИИ</summary>
        <fieldset className={styles.appearanceManualFields} disabled={pending}>
          <DesignPrompt label="Пожелания к оформлению" value={brief} onChange={setBrief} maxLength={600}
            placeholder="Сдержанная палитра, тёмно-зелёные кнопки, мягкие углы" />
          <p>ИИ предложит цвета, скругление и шрифт заголовков. Результат появится в предпросмотре.</p>
          <MaxDesignSuggestion editor={editor} brief={brief} busy={pending} label="Предложить стиль с ИИ" showPrevious={!draft} />
        </fieldset>
      </details>
      <div className={styles.createRow}>
        <Button type="submit" disabled={pending || !draft}>Сохранить оформление</Button>
        <Button type="button" variant="outline" disabled={pending || !draft} onClick={() => {
          setDraft(undefined);
          setStatus("");
        }}>Отменить изменения</Button>
      </div>
      <small role="status">{status || (draft ? "Есть несохранённые изменения." : "")}</small>
    </form>}
  </MaxModuleAppearanceLayout>;
}

function AssistantForm({ id, initial }: { id: string; initial: AssistantSettings }) {
  const [profile, setProfile] = useState<AssistantProfile>(initial.profile ?? { provider: "aitunnel", model: "", instructions: "", enabled: true });
  const [key, setKey] = useState("");
  const [savedKey, setSavedKey] = useState(initial.key_saved);
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState("");

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    try {
      const saved = await saveModuleAssistant(id, profile, key.trim());
      setSavedKey(saved.key_saved);
      setKey("");
      setStatus("Настройки помощника сохранены.");
    } catch (error) { setStatus(describeApiError(error)); }
    finally { setPending(false); }
  }

  return <form className={styles.projectForm} data-product-action="save_settings" onSubmit={save}>
    <div className={styles.formGrid}>
      <SettingOptions<AssistantProfile["provider"]> label="Провайдер" value={profile.provider}
        choices={[{ value: "aitunnel", label: "AITunnel" }, { value: "llmgw", label: "LLMGW" }]}
        onChange={provider => setProfile(current => ({ ...current, provider }))} />
      <label>Идентификатор модели<input value={profile.model} required maxLength={120} onChange={event => setProfile(current => ({ ...current, model: event.target.value }))} /></label>
    </div>
    <label>{savedKey ? "Новый ключ провайдера" : "Ключ провайдера"}<input type="password" autoComplete="new-password" value={key} maxLength={512} onChange={event => setKey(event.target.value)} /></label>
    <label>Инструкция помощнику<textarea value={profile.instructions} required maxLength={2000} onChange={event => setProfile(current => ({ ...current, instructions: event.target.value }))} placeholder="Ты помощник фитнес-тренера. Отвечай…" /></label>
    <label className={styles.inlineCheck}><input type="checkbox" checked={profile.enabled} onChange={event => setProfile(current => ({ ...current, enabled: event.target.checked }))} /> Показывать чат в приложении</label>
    <Button type="submit" disabled={pending}>Сохранить помощника</Button>
    {status && <small role="status">{status}</small>}
  </form>;
}

const vatRates = [
  "", "Без НДС", "0%", "10%", "20%", "10/110", "20/120",
  "5%", "7%", "5/105", "7/107", "22%", "22/122",
];

function ReceiptSettings({ id }: { id: string }) {
  const studio = useStudioScope();
  const [vat, setVat] = useState<number>();
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState("");
  const settings = useQuery({ queryKey: ["app-integrations", id], queryFn: () => getIntegrationCatalog(id) });
  const connection = settings.data?.connections.find(item => item.provider === "yookassa" && item.bound_to_project);
  const ready = connection?.status === "active" && connection.binding_status === "ready";
  const savedRate = connection?.binding_config?.receipt_vat_code;
  const rate = vat ?? (typeof savedRate === "number" ? savedRate : 0);
  const shopMode = connection?.public_config.shop_mode;

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    try {
      await saveModuleReceiptSettings(id, rate, shopMode === "test");
      setResult("Настройки чека предоплаты сохранены.");
      void settings.refetch();
    } catch (error) { setResult(describeApiError(error)); }
    finally { setPending(false); }
  }

  if (settings.isPending) return <p role="status">Проверяем подключение магазина…</p>;
  if (settings.error) return <div className={styles.projectForm}>
    <p role="alert">{describeApiError(settings.error)}</p>
    <Button type="button" variant="outline" disabled={settings.isFetching} onClick={() => void settings.refetch()}>
      Проверить снова
    </Button>
  </div>;
  const store = !connection ? "Не подключён" : !ready ? "Требует проверки"
    : shopMode === "test" ? "Тестовый" : shopMode === "live" ? "Боевой" : "Подключён, режим не подтверждён";
  const receipt = typeof savedRate === "number" ? vatRates[savedRate] : undefined;
  return <>
    <dl className={styles.integrationFacts}>
      <div><dt>Магазин</dt><dd>{store}</dd></div>
      <div><dt>НДС для чека предоплаты</dt><dd>{receipt || "Ставка не выбрана"}</dd></div>
    </dl>
    {!ready ? studio ? null : <Button variant="outline" asChild>
      <Link href={moduleLink(id, "modules", "services")}>
        {connection ? "Проверить подключение" : "Подключить магазин"}
      </Link>
    </Button> : <form className={styles.projectForm} data-product-action="save_settings" onSubmit={save}>
      {shopMode === "test" && <p>Магазин принимает только тестовые платежи.</p>}
      <SettingOptions<number> label="Ставка НДС для позиций чека" value={rate ?? undefined}
        choices={vatRates.slice(1).map((label, index) => ({ value: index + 1, label }))} onChange={setVat} />
      <Button type="submit" disabled={!rate || pending}>Сохранить настройки чека</Button>
      {result && <p role="status">{result}</p>}
    </form>}
  </>;
}

export function MaxModuleAppearance({ id, renderPreview, updateHref }: {
  id: string; renderPreview: RenderThemePreview; updateHref: string;
}) {
  const theme = useQuery(moduleThemeQuery(id));
  if (theme.data) return <ThemeForm id={id} initial={theme.data} renderPreview={renderPreview} updateHref={updateHref}
    retrying={theme.isFetching} retry={() => void theme.refetch()} />;
  return <section className={styles.workPanel} aria-label="Настройки оформления">
    {theme.isError ? <>
      <p role="alert">{describeApiError(theme.error)}</p>
      <Button type="button" variant="outline" disabled={theme.isFetching} onClick={() => void theme.refetch()}>Повторить загрузку</Button>
    </> : <p role="status">Загружаем настройки…</p>}
  </section>;
}

export function MaxModuleIntegrationSettings({ id, assistant, payments, onlinePayments }: {
  id: string; assistant: boolean; payments: boolean; onlinePayments: boolean;
}) {
  const chat = useQuery({ queryKey: ["max-module-assistant", id], queryFn: ({ signal }) => getModuleAssistant(id, signal), enabled: assistant });
  return <>
    {assistant && <section className={styles.workPanel} aria-labelledby="module-assistant-title">
      <h2 id="module-assistant-title">ИИ-помощник</h2>
      {chat.data ? <AssistantForm id={id} initial={chat.data} /> : <p>{chat.error ? describeApiError(chat.error) : "Загружаем настройки…"}</p>}
    </section>}
    {payments && <section className={styles.workPanel} aria-labelledby="module-receipt-title">
      <h2 id="module-receipt-title">Оплата через ЮKassa</h2>
      <p>{onlinePayments ? "ЮKassa входит в сборку. Сверьте магазин и чек перед публикацией."
        : "ЮKassa не входит в эту сборку. Здесь можно подготовить магазин и чек для следующей версии."}</p>
      <ReceiptSettings id={id} />
    </section>}
  </>;
}
