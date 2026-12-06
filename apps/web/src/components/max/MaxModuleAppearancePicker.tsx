"use client";

import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, Eye, Palette, SlidersHorizontal, Type } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiUrl } from "@/lib/api/client";
import {
  moduleAppearanceCatalogQuery, moduleAppearanceFontsPath, type ModuleAppearanceSelection, type ModulePalette, type ModuleTypography,
} from "@/lib/api/max-module-projects";
import styles from "./max-module-appearance.module.css";

export function useModuleAppearanceCatalog(enabled: boolean) {
  const query = useQuery({ ...moduleAppearanceCatalogQuery(), enabled });
  const stylesheet = enabled ? query.data?.font_stylesheet : undefined;
  useEffect(() => {
    if (stylesheet !== moduleAppearanceFontsPath) return;
    const url = new URL(apiUrl(moduleAppearanceFontsPath), window.location.origin);
    if ([...document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')].some(link => link.href === url.href)) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = url.href;
    if (url.origin !== window.location.origin) link.crossOrigin = "anonymous";
    document.head.append(link);
  }, [stylesheet]);
  return query;
}

type AppearancePane = "settings" | "preview";

export function MaxModuleAppearanceLayout({ children, preview, className = "", mobileSwitch = true, previewLabel = "Предпросмотр", mobilePane }: {
  children: ReactNode;
  preview: ReactNode;
  className?: string;
  mobileSwitch?: boolean;
  previewLabel?: string;
  mobilePane?: { value: AppearancePane; change: (pane: AppearancePane) => void };
}) {
  const [localPane, setLocalPane] = useState<AppearancePane>("settings");
  const pane = mobilePane?.value ?? localPane;
  const setPane = mobilePane?.change ?? setLocalPane;
  const layout = useRef<HTMLDivElement>(null);
  const settingsId = useId();
  const previewId = useId();
  function show(next: typeof pane) {
    if (pane === next) return;
    setPane(next);
    layout.current?.scrollIntoView?.({ block: "start" });
  }
  return <div className={`${styles.layout} ${className}`} data-pane={mobileSwitch ? pane : undefined} ref={layout}>
    {mobileSwitch && <div className={styles.mobileSwitch} role="group" aria-label="Панель оформления">
      <button type="button" aria-controls={settingsId} aria-pressed={pane === "settings"} onClick={() => show("settings")}>
        <SlidersHorizontal aria-hidden="true" />Настройки
      </button>
      <button type="button" aria-controls={previewId} aria-pressed={pane === "preview"} onClick={() => show("preview")}>
        <Eye aria-hidden="true" />{previewLabel}
      </button>
    </div>}
    <div id={settingsId} className={styles.settings}>{children}</div>
    <div id={previewId} className={styles.preview}>{preview}</div>
  </div>;
}

function ModeSwitch({ label, modes, alternate, switchMode }: {
  label: string; modes: [string, string]; alternate: boolean; switchMode: (alternate: boolean) => void;
}) {
  return <div className={styles.modeSwitch} role="group" aria-label={label}>
    {modes.map((mode, index) => <button key={mode} type="button" aria-pressed={alternate === Boolean(index)}
      onClick={() => switchMode(Boolean(index))}>{mode}</button>)}
  </div>;
}

function CatalogField<T extends { id: string }>({ label, kind, options, selected, initialCount, choose, render }: {
  label: string; kind: "palette" | "typography"; options: T[]; selected?: string | null; initialCount: number;
  choose: (value: string) => void; render: (item: T) => ReactNode;
}) {
  const name = useId();
  const moreId = useId();
  const [expanded, setExpanded] = useState(false);
  const visible = expanded ? options : options.filter((item, index) => index < initialCount || item.id === selected);
  return <fieldset className={styles.catalog}>
    <legend className="sr-only">{label}</legend>
    {options.length === 0 && <p>В этом разделе пока нет вариантов.</p>}
    <div id={moreId} className={styles.cards} data-kind={kind}>
      {visible.map(item => <label key={item.id} className={styles.choice}>
        <input type="radio" name={name} value={item.id} checked={selected === item.id} onChange={() => choose(item.id)} />
        <span className={styles.choiceFace}>{render(item)}<span className={styles.check} aria-hidden="true"><Check /></span></span>
      </label>)}
    </div>
    {options.length > initialCount && <Button type="button" variant="ghost" size="sm" className={styles.more}
      aria-expanded={expanded} aria-controls={moreId} onClick={() => setExpanded(value => !value)}>
      {expanded ? "Свернуть список" : `Показать все (${options.length})`} <ChevronDown aria-hidden="true" />
    </Button>}
  </fieldset>;
}

function PaletteCard({ item }: { item: ModulePalette }) {
  const { primary, background, highlight } = item.colors;
  return <>
    <span className={styles.swatches} aria-hidden="true" data-triple={Boolean(highlight)}>
      {[primary, background, highlight].filter(Boolean).map((color, index) =>
        <i key={index} style={{ backgroundColor: color ?? undefined }} />)}
    </span>
    <strong>{item.name}</strong>
  </>;
}

function TypographyCard({ item }: { item: ModuleTypography }) {
  return <>
    <span className={styles.fontSample} aria-hidden="true">
      <span style={{ fontFamily: item.heading_stack, "--appearance-heading-scale": item.heading_scale } as CSSProperties}>
        Заголовок экрана
      </span>
      <small style={{ fontFamily: item.body_stack }}>Обычный текст приложения</small>
    </span>
    <strong>{item.heading === item.body ? item.heading : `${item.heading} + ${item.body}`}</strong>
  </>;
}

function ColorLegend({ item }: { item: ModulePalette }) {
  const { primary, background, highlight } = item.colors;
  return <div className={styles.colorLegend} aria-label="Цвета выбранной палитры">
    {([["Кнопки", primary], ["Фон", background], ["Акцент", highlight]] as const).map(([label, color]) => color &&
      <span key={label}><i style={{ backgroundColor: color }} aria-hidden="true" />{label} <code>{color.toUpperCase()}</code></span>)}
  </div>;
}

export function MaxModuleAppearancePicker({ catalog, selection, onChange, manual, disabled }: {
  catalog: ReturnType<typeof useModuleAppearanceCatalog>;
  selection: ModuleAppearanceSelection;
  onChange: (selection: ModuleAppearanceSelection) => void;
  manual?: { colors: boolean; font: boolean };
  disabled?: boolean;
}) {
  const paletteTitle = useId();
  const typeTitle = useId();
  const [useTriples, setTriples] = useState<boolean>();
  const [usePairs, setPairs] = useState<boolean>();
  if (!catalog.data) return <div className={styles.card}>
    {catalog.isError ? <>
      <p role="alert">Не удалось загрузить цвета и шрифты.</p>
      <Button type="button" variant="outline" disabled={catalog.isFetching} onClick={() => void catalog.refetch()}>
        Повторить загрузку
      </Button>
    </> : <p role="status">Загружаем цвета и шрифты…</p>}
  </div>;

  const { palettes, typography } = catalog.data;
  const palette = palettes.find(item => item.id === selection.palette_id);
  const type = typography.find(item => item.id === selection.typography_id);
  const triples = useTriples ?? Boolean(palette?.colors.highlight);
  const pairs = usePairs ?? Boolean(type && type.heading !== type.body);
  return <fieldset className={styles.picker} disabled={disabled}>
    <legend className="sr-only">Каталог оформления</legend>
    <section className={styles.card} aria-labelledby={paletteTitle}>
      <header className={styles.cardHeading}>
        <div><h2 id={paletteTitle}><Palette aria-hidden="true" />Цветовая палитра</h2><p>Цвет кнопок, фон и акцент на экране.</p></div>
        <ModeSwitch label="Количество цветов" modes={["Пары", "Тройки"]} alternate={triples} switchMode={setTriples} />
      </header>
      <CatalogField key={String(triples)} label="Цветовые палитры" kind="palette" initialCount={6}
        options={palettes.filter(item => Boolean(item.colors.highlight) === triples)} selected={selection.palette_id}
        choose={id => onChange({ ...selection, palette_id: id })} render={item => <PaletteCard item={item} />} />
      <div className={styles.selection}>
        {palette ? <ColorLegend item={palette} /> : <p>{manual?.colors ? "Используются цвета из ручных настроек." : "Используются цвета шаблона."}</p>}
        {selection.palette_id && <Button type="button" variant="ghost" size="sm"
          onClick={() => { setTriples(undefined); onChange({ ...selection, palette_id: null }); }}>Сбросить цвета</Button>}
      </div>
    </section>
    <section className={styles.card} aria-labelledby={typeTitle}>
      <header className={styles.cardHeading}>
        <div><h2 id={typeTitle}><Type aria-hidden="true" />Шрифты</h2><p>Шрифты для заголовков и обычного текста.</p></div>
        <ModeSwitch label="Типографика" modes={["Один шрифт", "Пары"]} alternate={pairs} switchMode={setPairs} />
      </header>
      <CatalogField key={String(pairs)} label="Варианты шрифтов" kind="typography" initialCount={4}
        options={typography.filter(item => (item.heading !== item.body) === pairs)} selected={selection.typography_id}
        choose={id => onChange({ ...selection, typography_id: id })} render={item => <TypographyCard item={item} />} />
      <div className={styles.selection}>
        {type ? <div className={styles.fontLegend} aria-label="Выбранные шрифты">
          {type.heading === type.body ? <span>Заголовки и текст <strong>{type.body}</strong></span>
            : <><span>Заголовки <strong>{type.heading}</strong></span><span>Текст <strong>{type.body}</strong></span></>}
        </div> : <p>{manual?.font ? "Используется шрифт из ручных настроек." : "Используются шрифты шаблона."}</p>}
        {selection.typography_id && <Button type="button" variant="ghost" size="sm"
          onClick={() => { setPairs(undefined); onChange({ ...selection, typography_id: null }); }}>Сбросить шрифты</Button>}
      </div>
    </section>
  </fieldset>;
}
