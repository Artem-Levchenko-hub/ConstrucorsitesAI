"use client";

import { useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { describeApiError } from "@/lib/api/errors";
import { getIntegrationCatalog, saveModuleReceiptSettings } from "@/lib/api/app-integrations";
import {
  getModuleAssistant, getModuleTheme, saveModuleAssistant, saveModuleTheme, suggestModuleTheme,
  type AssistantProfile, type AssistantSettings, type ModuleTheme, type ModuleThemeState,
} from "@/lib/api/max-module-projects";
import styles from "./max-module-composer.module.css";

function ThemeForm({ id, initial, changed }: { id: string; initial: ModuleThemeState; changed: () => void }) {
  const [theme, setTheme] = useState(initial.theme);
  const [version, setVersion] = useState(initial.version);
  const [brief, setBrief] = useState("");
  const [intent, setIntent] = useState<{ brief: string; id: string }>();
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState("");
  const change = <K extends keyof ModuleTheme>(field: K, value: ModuleTheme[K]) => setTheme(current => ({ ...current, [field]: value }));

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPending(true);
    try {
      const saved = await saveModuleTheme(id, { theme, version });
      setVersion(saved.version);
      setStatus("Оформление сохранено.");
      changed();
    } catch (error) { setStatus(describeApiError(error)); }
    finally { setPending(false); }
  }

  async function suggest() {
    const text = brief.trim();
    if (text.length < 3 || pending) return;
    const requestId = intent?.brief === text ? intent.id : crypto.randomUUID();
    setIntent({ brief: text, id: requestId });
    setPending(true);
    try {
      setTheme(await suggestModuleTheme(id, text, requestId));
      setStatus("Предложение готово. Сохраните его, чтобы применить.");
      setIntent(undefined);
    } catch (error) { setStatus(describeApiError(error)); }
    finally { setPending(false); }
  }

  return <form className={styles.projectForm} onSubmit={save}>
    <div className={styles.themeSample} style={{ backgroundColor: theme.surface, borderRadius: theme.radius }}>
      <strong>Экран клиента</strong><span style={{ backgroundColor: theme.accent, borderRadius: theme.radius }}>Главное действие</span>
    </div>
    <div className={styles.formGrid}>
      <label>Акцент<input type="color" value={theme.accent} onChange={event => change("accent", event.target.value)} /></label>
      <label>Фон карточек<input type="color" value={theme.surface} onChange={event => change("surface", event.target.value)} /></label>
      <label>Скругление<select value={theme.radius} onChange={event => change("radius", Number(event.target.value) as ModuleTheme["radius"])}>
        {[4, 8, 12, 16, 20].map(value => <option key={value} value={value}>{value} px</option>)}
      </select></label>
      <label>Шрифт заголовков<select value={theme.font} onChange={event => change("font", event.target.value as ModuleTheme["font"])}>
        <option value="system">Системный</option><option value="sans">Без засечек</option><option value="serif">С засечками</option>
      </select></label>
    </div>
    <label>Пожелания к оформлению<textarea value={brief} onChange={event => setBrief(event.target.value)} maxLength={600} placeholder="Сдержанная палитра, тёмно-зелёные кнопки, мягкие углы" /></label>
    <div className={styles.createRow}>
      <Button type="submit" disabled={pending}>Сохранить оформление</Button>
      <Button type="button" variant="outline" disabled={pending || brief.trim().length < 3} onClick={() => void suggest()}>Предложить стиль с ИИ</Button>
    </div>
    {status && <small role="status">{status}</small>}
  </form>;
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

  return <form className={styles.projectForm} onSubmit={save}>
    <div className={styles.formGrid}>
      <label>Провайдер<select value={profile.provider} onChange={event => setProfile(current => ({ ...current, provider: event.target.value as AssistantProfile["provider"] }))}>
        <option value="aitunnel">AITunnel</option><option value="llmgw">LLMGW</option>
      </select></label>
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
    {!ready ? <Button variant="outline" asChild>
      <Link href={`/max/${encodeURIComponent(id)}/integrations?tab=services`}>
        {connection ? "Проверить подключение" : "Подключить магазин"}
      </Link>
    </Button> : <form className={styles.projectForm} onSubmit={save}>
      {shopMode === "test" && <p>Магазин принимает только тестовые платежи.</p>}
      <label>Ставка НДС для позиций чека<select required value={rate || ""} onChange={event => setVat(Number(event.target.value))}>
        <option value="">Выберите ставку вашего магазина</option>
        {vatRates.slice(1).map((label, index) => <option value={index + 1} key={label}>{label}</option>)}
      </select></label>
      <Button type="submit" disabled={!rate || pending}>Сохранить настройки чека</Button>
      {result && <p role="status">{result}</p>}
    </form>}
  </>;
}

export function MaxModuleAppearance({ id, changed }: { id: string; changed: () => void }) {
  const theme = useQuery({ queryKey: ["max-module-theme", id], queryFn: ({ signal }) => getModuleTheme(id, signal) });
  return <section className={styles.workPanel} aria-labelledby="module-appearance-title">
    <h2 id="module-appearance-title">Оформление</h2>
    {theme.data ? <ThemeForm id={id} initial={theme.data} changed={changed} /> : <p>{theme.error ? describeApiError(theme.error) : "Загружаем настройки…"}</p>}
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
