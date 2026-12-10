"use client";

import { useEffect, useId, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, ChevronLeft, ChevronRight, Eye, Palette, SlidersHorizontal, Type } from "lucide-react";
import { Button } from "@/components/ui/button";
import { apiUrl } from "@/lib/api/client";
import {
  moduleAppearanceCatalogQuery, moduleAppearanceFontsPath, type ModuleCatalogChoices, type ModuleCustomColors, type ModulePalette, type ModuleProjectAppearance, type ModuleTypography,
} from "@/lib/api/max-module-projects";
import { isModuleColor, moduleColorContrastHint, readableModuleColors } from "@/lib/max-module-colors";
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

function ModeSwitch<T extends string>({ label, modes, active, switchMode }: {
  label: string; modes: readonly (readonly [T, string])[]; active: T; switchMode: (mode: T) => void;
}) {
  return <div className={styles.modeSwitch} role="group" aria-label={label}>
    {modes.map(([id, title]) => <button key={id} type="button" aria-pressed={active === id}
      onClick={() => switchMode(id)}>{title}</button>)}
  </div>;
}

const paletteModes = [["pairs", "Пары"], ["triples", "Тройки"], ["custom", "Своя"]] as const;
const fontModes = [["single", "Один шрифт"], ["pairs", "Пары"]] as const;
const choicesPerPage = 4;
const defaultCustomColors = { accent: "#2447C8", surface: "#EEF2FF" };

function CustomColorField({ label, value, choose }: { label: string; value: string; choose: (value: string) => void }) {
  const [hex, setHex] = useState<string>();
  return <div className={styles.customColorField}>
    <input type="color" aria-label={label} value={value.toLowerCase()} onChange={event => choose(event.target.value)} />
    <div><span>{label}</span>
      <input type="text" inputMode="text" spellCheck={false} aria-label={`${label}, HEX`} maxLength={7}
        value={hex ?? value.toUpperCase()} onBlur={() => setHex(undefined)} onChange={event => {
          const next = event.target.value;
          setHex(next);
          if (isModuleColor(next)) choose(next);
        }} />
    </div>
  </div>;
}

function CustomColors({ value, choose }: { value: ModuleCustomColors; choose: (value: ModuleCustomColors) => void }) {
  return <div role="group" aria-label="Свои цвета" className={styles.customColors}>
    {([["accent", "Цвет кнопок"], ["surface", "Фон карточек"]] as const).map(([field, label]) =>
      <CustomColorField key={field} label={label} value={value[field]} choose={color => choose({ ...value, [field]: color })} />)}
    {!readableModuleColors(value) && <p role="alert">{moduleColorContrastHint}</p>}
  </div>;
}

function CatalogField<T extends { id: string }>({ label, kind, options, selected, choose, render, details }: {
  label: string; kind: "palette" | "typography"; options: T[]; selected?: string | null;
  choose: (value: string) => void; render: (item: T) => ReactNode; details: ReactNode;
}) {
  const name = useId();
  const [requestedPage, setPage] = useState<number>();
  const pageCount = Math.ceil(options.length / choicesPerPage);
  const selectedPage = Math.floor(Math.max(0, options.findIndex(item => item.id === selected)) / choicesPerPage);
  const page = Math.min(requestedPage ?? selectedPage, Math.max(0, pageCount - 1));
  const pageOptions = options.slice(page * choicesPerPage, (page + 1) * choicesPerPage);

  return <fieldset className={styles.catalog}>
    <legend className="sr-only">{label}</legend>
    {options.length === 0 ? <p>В этом разделе пока нет вариантов.</p> :
      <div id={name} className={styles.cards} data-kind={kind} oai-annotation-container="">
        {pageOptions.map(item => <label key={item.id} className={styles.choice} oai-annotatable="">
          <input data-product-action={kind === "palette" ? "choose_palette" : "choose_typography"} type="radio" name={name} value={item.id} checked={selected === item.id} onChange={() => choose(item.id)} />
          <span className={styles.choiceFace}>{render(item)}<span className={styles.check} aria-hidden="true"><Check /></span></span>
        </label>)}
      </div>}
    <div className={styles.catalogFooter}>
      <div className={styles.selection}>{details}</div>
      {pageCount > 1 && <div className={styles.pagination} role="group" aria-label={`Страницы каталога «${label}»`}>
        <button type="button" aria-controls={name} aria-label={`Предыдущая страница — ${label}`} aria-disabled={page === 0}
          onClick={() => { if (page > 0) setPage(page - 1); }}><ChevronLeft aria-hidden="true" /></button>
        <span aria-live="polite" aria-atomic="true">{page + 1} / {pageCount}</span>
        <button type="button" aria-controls={name} aria-label={`Следующая страница — ${label}`} aria-disabled={page === pageCount - 1}
          onClick={() => { if (page < pageCount - 1) setPage(page + 1); }}><ChevronRight aria-hidden="true" /></button>
      </div>}
    </div>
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
        Заголовок
      </span>
      <small style={{ fontFamily: item.body_stack }}>Текст приложения</small>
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

export function MaxModuleAppearancePicker({ catalog, selection, onChange, manual, choices, disabled, allowCustom = false }: {
  catalog: ReturnType<typeof useModuleAppearanceCatalog>;
  selection: ModuleProjectAppearance;
  onChange: (selection: ModuleProjectAppearance) => void;
  manual?: { colors: boolean; font: boolean };
  choices?: ModuleCatalogChoices;
  disabled?: boolean;
  allowCustom?: boolean;
}) {
  const paletteTitle = useId();
  const typeTitle = useId();
  const [requestedPaletteMode, setPaletteMode] = useState<(typeof paletteModes)[number][0]>();
  const [requestedFontMode, setFontMode] = useState<(typeof fontModes)[number][0]>();
  if (!catalog.data) return <div className={styles.card}>
    {catalog.isError ? <>
      <p role="alert">Не удалось загрузить цвета и шрифты.</p>
      <Button type="button" variant="outline" disabled={catalog.isFetching} onClick={() => void catalog.refetch()}>
        Повторить загрузку
      </Button>
    </> : <p role="status">Загружаем цвета и шрифты…</p>}
  </div>;

  const palettes = choices ? catalog.data.palettes.filter(item => choices.palette_ids.includes(item.id)) : catalog.data.palettes;
  const typography = choices ? catalog.data.typography.filter(item => choices.typography_ids.includes(item.id)) : catalog.data.typography;
  const palette = palettes.find(item => item.id === selection.palette_id);
  const type = typography.find(item => item.id === selection.typography_id);
  const paletteMode = requestedPaletteMode ?? (selection.custom_colors ? "custom" : palette?.colors.highlight ? "triples" : "pairs");
  const fontMode = requestedFontMode ?? (type && type.heading !== type.body ? "pairs" : "single");
  function chooseCustomColors(custom_colors: ModuleCustomColors) {
    onChange({ ...selection, palette_id: null, custom_colors });
  }
  const paletteDetails = <>
    {palette ? <ColorLegend item={palette} /> : <p>{selection.custom_colors ? "Используются свои цвета." : manual?.colors ? "Используются цвета из ручных настроек." : "Используются цвета шаблона."}</p>}
    {(selection.palette_id || selection.custom_colors) && <Button type="button" variant="ghost" size="sm"
      onClick={() => { setPaletteMode(undefined); onChange({ ...selection, palette_id: null, custom_colors: null }); }}>Сбросить цвета</Button>}
  </>;
  const fontDetails = <>
    {type ? <div className={styles.fontLegend} aria-label="Выбранные шрифты">
      {type.heading === type.body ? <span>Заголовки и текст <strong>{type.body}</strong></span>
        : <><span>Заголовки <strong>{type.heading}</strong></span><span>Текст <strong>{type.body}</strong></span></>}
    </div> : <p>{manual?.font ? "Используется шрифт из ручных настроек." : "Используются шрифты шаблона."}</p>}
    {selection.typography_id && <Button type="button" variant="ghost" size="sm"
      onClick={() => { setFontMode(undefined); onChange({ ...selection, typography_id: null }); }}>Сбросить шрифты</Button>}
  </>;
  return <fieldset className={styles.picker} disabled={disabled}>
    <legend className="sr-only">Каталог оформления</legend>
    <section className={styles.card} aria-labelledby={paletteTitle}>
      <header className={styles.cardHeading}>
        <h2 id={paletteTitle}><Palette aria-hidden="true" />Цветовая палитра</h2>
        <ModeSwitch label="Цветовая палитра" modes={allowCustom ? paletteModes : paletteModes.slice(0, 2)} active={paletteMode}
          switchMode={mode => {
            setPaletteMode(mode);
            if (mode === "custom" && !selection.custom_colors) {
              const colors = palette && { accent: palette.colors.primary, surface: palette.colors.background };
              chooseCustomColors(colors && readableModuleColors(colors) ? colors : defaultCustomColors);
            }
          }} />
      </header>
      {paletteMode === "custom" ? <>
        <CustomColors value={selection.custom_colors ?? defaultCustomColors} choose={chooseCustomColors} />
        <div className={styles.catalogFooter}><div className={styles.selection}>{paletteDetails}</div></div>
      </> :
        <CatalogField key={paletteMode} label="Цветовые палитры" kind="palette"
          options={palettes.filter(item => Boolean(item.colors.highlight) === (paletteMode === "triples"))} selected={selection.palette_id}
          choose={id => onChange({ ...selection, palette_id: id, custom_colors: null })} render={item => <PaletteCard item={item} />}
          details={paletteDetails} />}
    </section>
    <section className={styles.card} aria-labelledby={typeTitle}>
      <header className={styles.cardHeading}>
        <h2 id={typeTitle}><Type aria-hidden="true" />Шрифты</h2>
        <ModeSwitch label="Типографика" modes={fontModes} active={fontMode} switchMode={setFontMode} />
      </header>
      <CatalogField key={fontMode} label="Варианты шрифтов" kind="typography"
        options={typography.filter(item => (item.heading !== item.body) === (fontMode === "pairs"))} selected={selection.typography_id}
        choose={id => onChange({ ...selection, typography_id: id })} render={item => <TypographyCard item={item} />}
        details={fontDetails} />
    </section>
  </fieldset>;
}
