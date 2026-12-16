import type { CSSProperties, ReactNode } from "react";
import { InterfaceImage, type VisualImage } from "./interface-image";
import styles from "./interface-visual.module.css";

export type VisualArtwork = {
  background: string;
  image?: VisualImage | null;
  shapes: Array<
    | { kind: "rect"; x: number; y: number; width: number; height: number; radius?: number; color: string }
    | { kind: "circle"; x: number; y: number; radius: number; color: string }
    | { kind: "line"; points: [number, number][]; width: number; color: string }
    | { kind: "path"; d: string; color: string }
  >;
};

export type VisualActionArt = {
  shapes: VisualArtwork["shapes"];
  image?: VisualImage | null;
  motion?: { rotate: number; rise: number; scale: number; duration_ms: number } | null;
};

// These are the actual @font-face names in the appearance catalog shared by
// the editor, Chromium reviewer and installed app. OS fallbacks differ in width.
const fontFamilies = {
  sans: '"Yleum Module Golos Text", system-ui, sans-serif',
  serif: '"Yleum Module Literata", Georgia, serif',
  mono: '"Yleum Module JetBrains Mono", monospace',
  condensed: '"Yleum Module IBM Plex Sans", "Arial Narrow", sans-serif',
  rounded: '"Yleum Module Rubik", ui-rounded, sans-serif',
  display: '"Yleum Module Unbounded", "Arial Black", sans-serif',
};

type DirectionFont = keyof typeof fontFamilies;
type VisualAlignment = "left" | "center" | "right";
type Corners = [number, number, number, number];
const partNames = ["action", "field", "price", "status", "header", "navigation", "selected"] as const;
type PartName = typeof partNames[number];
type VisualPart = {
  fill?: string | null;
  ink?: string | null;
  outline?: string | null;
  edge?: "solid" | "dashed" | "dotted" | "double" | null;
  stroke?: number | null;
  corners?: Corners | null;
  font?: DirectionFont | null;
  weight?: number | null;
};

type Composition = "atelier" | "journal" | "studio";

// Only the small navigation bar needs short labels. Keep full titles on pages and in menus.
const dockLabels = new Map([
  ["Расписание", "График"], ["Выдача заказов", "Выдача"], ["Итоги работы", "Итоги"],
  ["Мои заявки", "Заявки"], ["Бронь ресурсов", "Ресурсы"], ["Брони ресурсов", "Ресурсы"],
  ["Расчёт цены", "Расчёт"], ["Настройка ИИ", "ИИ"], ["ИИ по анкете", "ИИ"],
  ["Активность", "Итоги"], ["Статистика", "Итоги"], ["Товары и услуги", "Каталог"],
  ["Ресурсы и брони", "Ресурсы"], ["Настройка ИИ-задачи", "ИИ"],
  ["Настройка анкет", "Анкеты"], ["Настройка тарифов", "Тарифы"], ["Управление заявками", "Заявки"],
]);

export function compactDockLabel(label: string) {
  if (label === "Напоминания" || label === "Настройка напоминаний") return <>Напоми<wbr />нания</>;
  return dockLabels.get(label) ?? label;
}

type VisualFormDirection = {
  columns?: 1 | 2 | null;
  action_align?: VisualAlignment | "stretch" | null;
  action_width?: number | null;
  gap?: number | null;
  padding?: number | null;
  surface?: "plain" | "panel" | "outline" | "tinted" | null;
  field_style?: "outline" | "filled" | "underline" | null;
};

export type VisualDirection = {
  composition?: Composition | null;
  parts?: Partial<Record<PartName, VisualPart | null>> | null;
  form?: VisualFormDirection | null;
  catalog_action?: VisualFormDirection["action_align"];
  card_corners?: Corners | null;
  texture?: "dots" | "grid" | "stripes" | "none" | null;
  rhythm?: "equal" | "lead" | "alternate" | null;
  paper?: string | null;
  ink?: string | null;
  surface?: string | null;
  accent?: string | null;
  outline?: string | null;
  shadow_color?: string | null;
  font?: DirectionFont | null;
  heading_font?: DirectionFont | null;
  heading_size?: number | null;
  heading_weight?: number | null;
  tracking?: number | null;
  uppercase?: boolean | null;
  align?: VisualAlignment | null;
  stroke?: number | null;
  radius?: number | null;
  button_radius?: number | null;
  gap?: number | null;
  padding?: number | null;
  shadow_x?: number | null;
  shadow_y?: number | null;
  shadow_blur?: number | null;
  columns?: 1 | 2 | null;
  enter?: "rise" | "slide" | "fade" | "none" | null;
  press?: "push" | "lift" | "tilt" | "none" | null;
  duration_ms?: number | null;
};

// Opt in on a role or a single screen. Explicit project and screen decisions
// stay on top, including zero radii, zero strokes and disabled motion.
export const compositionDefaults: Record<Composition, VisualDirection> = {
  atelier: {
    paper: "#fdfbfa", surface: "#f7f1ec", ink: "#2b1e1b", accent: "#791328",
    font: "sans", heading_font: "serif", heading_size: 36, heading_weight: 400, tracking: -4,
    radius: 13, button_radius: 12, gap: 14, padding: 16, enter: "fade", press: "push", duration_ms: 210,
  },
  journal: {
    paper: "#f7f6ed", surface: "#eeefe3", ink: "#142d27", accent: "#18503c",
    font: "sans", heading_font: "sans", heading_size: 40, heading_weight: 800, tracking: -4,
    radius: 4, button_radius: 24, gap: 16, padding: 16, enter: "rise", press: "lift", duration_ms: 230,
  },
  studio: {
    paper: "#f3f6fa", surface: "#ffffff", ink: "#17263b", accent: "#214fbb",
    font: "sans", heading_font: "sans", heading_size: 28, heading_weight: 700, tracking: -3,
    radius: 16, button_radius: 10, gap: 10, padding: 14, press: "push", duration_ms: 160,
  },
};

export type VisualComponent = {
  slot: "top" | "body" | "bottom";
  title: string;
  caption?: string | null;
  eyebrow?: string | null;
  artwork?: VisualArtwork | null;
  art_position?: "top" | "left" | "right" | "bottom";
  background?: string | null;
  ink?: string | null;
  align?: VisualAlignment | null;
  span?: 1 | 2;
  radius?: number | null;
  tilt?: number | null;
};

function color(value?: string | null) {
  return value && /^#[0-9a-f]{6}$/i.test(value) ? value : undefined;
}

function pixel(value?: number | null) {
  return typeof value === "number" && Number.isFinite(value) ? `${value}px` : undefined;
}

const rgbOffsets = [1, 3, 5];

function luminance(hex: string) {
  return rgbOffsets.reduce((sum, offset, index) => {
    const channel = Number.parseInt(hex.slice(offset, offset + 2), 16) / 255;
    const linear = channel <= .04045 ? channel / 12.92 : ((channel + .055) / 1.055) ** 2.4;
    return sum + linear * [.2126, .7152, .0722][index];
  }, 0);
}

function mixColor(from: string, to: string, amount: number) {
  return `#${rgbOffsets.map(offset => {
    const start = Number.parseInt(from.slice(offset, offset + 2), 16);
    const end = Number.parseInt(to.slice(offset, offset + 2), 16);
    return Math.round(start + (end - start) * amount).toString(16).padStart(2, "0");
  }).join("")}`;
}

function isDarkColor(background: string) {
  return luminance(background) < .179;
}

function readableInk(background: string, preferred?: string) {
  if (preferred) {
    const inkLight = luminance(preferred) + .05;
    const paperLight = luminance(background) + .05;
    if (Math.max(inkLight, paperLight) / Math.min(inkLight, paperLight) >= 4.5) return preferred;
  }
  return isDarkColor(background) ? "#ffffff" : "#000000";
}

export function readableGradient(fill: string, fade: string, ink: string, angle = 135) {
  // With linear-light interpolation, luminance stays between the two stops.
  // Both must be on the same side of the text, even for a very narrow dip.
  const from = luminance(fill) + .05;
  const to = luminance(fade) + .05;
  const text = luminance(ink) + .05;
  if (Math.min(from, to) / text >= 4.5 || text / Math.max(from, to) >= 4.5) {
    return `linear-gradient(${angle}deg in srgb-linear, ${fill}, ${fade})`;
  }
}

function errorInk(background: string) {
  return readableInk(background, isDarkColor(background) ? "#ffaaa5" : "#a01c27");
}

function backgroundForInk(ink?: string) {
  return ink && !isDarkColor(ink) ? "#17191b" : "#f6f4ee";
}

function paletteTokens({ paper: paperColor, ink: inkColor, surface: surfaceColor, accent: accentColor }: {
  paper?: string; ink?: string; surface?: string; accent?: string;
}) {
  const paper = paperColor ?? surfaceColor ?? backgroundForInk(inkColor);
  const dark = isDarkColor(paper);
  const surface = surfaceColor ?? mixColor(paper, dark ? "#ffffff" : "#000000", dark ? .076 : .045);
  const ink = readableInk(paper, inkColor ?? (dark ? "#f6f4ee" : "#17191b"));
  const onSurface = readableInk(surface, inkColor ?? ink);
  const accent = accentColor ?? ink;
  const onAccent = readableInk(accent, paper);
  // Existing components share one accent token for links and filled controls.
  const control = readableInk(paper, accent);
  const onControl = readableInk(control, paper);
  const surfaceControl = readableInk(surface, accent);
  const onSurfaceControl = readableInk(surfaceControl, surface);
  const selection = mixColor(surface, accent, .18);
  const onSelection = readableInk(selection, onSurface);
  const muted = readableInk(paper, mixColor(paper, ink, .76));
  const mutedSurface = readableInk(surface, mixColor(surface, onSurface, .76));
  const line = mixColor(surface, onSurface, .36);
  return { paper, dark, surface, ink, onSurface, accent, onAccent, control, onControl, surfaceControl, onSurfaceControl,
    selection, onSelection, muted, mutedSurface, line };
}

type DirectionAttributes = {
  style?: CSSProperties;
  "data-composition"?: Composition;
  "data-visual-parts"?: string;
  "data-visual-texture"?: VisualDirection["texture"];
  "data-visual-rhythm"?: VisualDirection["rhythm"];
  "data-visual-direction"?: "";
  "data-visual-colors"?: "";
  "data-visual-accent"?: "";
  "data-visual-columns"?: 1 | 2;
  "data-visual-enter"?: NonNullable<VisualDirection["enter"]>;
  "data-visual-press"?: NonNullable<VisualDirection["press"]>;
  "data-visual-form-design"?: "";
  "data-visual-catalog-action"?: NonNullable<VisualDirection["catalog_action"]>;
  "data-visual-form-columns"?: 1 | 2;
  "data-visual-form-align"?: NonNullable<VisualFormDirection["action_align"]>;
  "data-visual-form-padding"?: "";
  "data-visual-form-surface"?: NonNullable<VisualFormDirection["surface"]>;
  "data-visual-form-field-style"?: NonNullable<VisualFormDirection["field_style"]>;
};

export function partAppearance(part: VisualPart, background?: string) {
  const { edge, stroke, corners, weight, font } = part;
  const fill = color(part.fill);
  const ink = color(part.ink);
  const surface = fill ?? background;
  const outline = color(part.outline);
  return {
    fill,
    ink: (fill || ink) && surface ? readableInk(surface, ink) : ink,
    border: stroke != null || outline || edge
      ? `${pixel(stroke) ?? "1px"} ${edge ?? "solid"} ${outline ?? "currentColor"}` : undefined,
    radius: corners?.map(pixel).join(" "),
    font: font ? fontFamilies[font] : undefined,
    weight: weight ?? undefined,
  };
}

function partTokens(
  base: VisualDirection | null | undefined, screen: VisualDirection | null | undefined,
  backgrounds: Partial<Record<PartName, string>>,
) {
  const vars: Record<string, string | number> = {};
  for (const name of partNames) {
    const overrides = Object.entries(screen?.parts?.[name] ?? {}).filter(([, value]) => value != null);
    const part = { ...base?.parts?.[name], ...Object.fromEntries(overrides) };
    const appearance = partAppearance(part, backgrounds[name]);
    for (const [key, value] of Object.entries(appearance)) {
      if (value != null) vars[`--part-${name}-${key}`] = value;
    }
  }
  const names = Object.keys(vars).map(key => key.slice("--part-".length)).join(" ");
  return { vars, names: names || undefined };
}

export function directionProps(
  base?: VisualDirection | null, override?: VisualDirection | null, theme?: CSSProperties,
): DirectionAttributes {
  const directions = [base, override];
  if (!directions.some(value => value && Object.values(value).some(field => field != null))) return {};
  // Local appearance edits use their own selectors to preserve the ambient theme.
  const global = directions.some(value => value && Object.entries(value).some(
    ([key, field]) => field != null && !["parts", "texture", "form", "catalog_action"].includes(key),
  ));
  const composition = override?.composition ?? base?.composition ?? undefined;
  const defaults = composition && compositionDefaults[composition];
  const get = <Key extends keyof VisualDirection>(key: Key) =>
    override?.[key] ?? base?.[key] ?? defaults?.[key] ?? undefined;
  const form = <Key extends keyof VisualFormDirection>(key: Key) =>
    override?.form?.[key] ?? base?.form?.[key] ?? undefined;
  const formColumns = form("columns");
  const formSurface = form("surface");
  const formField = form("field_style");
  const formGap = pixel(form("gap"));
  const formPadding = pixel(form("padding"));
  const actionWidth = form("action_width");
  const formActionWidth = typeof actionWidth === "number" && Number.isFinite(actionWidth) ? `${actionWidth}%` : undefined;
  const formAlign = form("action_align") ?? (formActionWidth ? "stretch" : undefined);
  const tokens = theme as Record<string, string | undefined> | undefined;
  const paper = color(get("paper"));
  const ink = color(get("ink"));
  const surface = color(get("surface"));
  const accent = color(get("accent"));
  // An accent alone must not replace the ambient palette (including system dark mode).
  const palette = (paper || ink || surface) ? paletteTokens({
    paper: paper ?? color(tokens?.["--wash"] ?? tokens?.["--preview-background"] ?? tokens?.["--preview-surface"]),
    ink: ink ?? color(tokens?.["--ink"] ?? tokens?.["--preview-ink"]),
    surface: surface ?? color(tokens?.["--module-surface"] ?? tokens?.["--preview-surface"]),
    accent: accent ?? color(tokens?.["--module-accent"] ?? tokens?.["--preview-accent"]),
  }) : undefined;
  const action = palette?.accent ?? accent;
  // Only an explicit direction sets a shared fill. Stock actions may be tonal.
  const parts = partTokens(base, override, {
    header: palette?.surface, navigation: palette?.surface, selected: palette?.selection,
    action, field: palette?.surface, price: palette?.surface, status: palette?.surface,
  });
  const outline = color(get("outline")) ?? palette?.line;
  const body = get("font");
  const font = body ? fontFamilies[body] : undefined;
  const heading = get("heading_font") ?? body;
  const headingFont = heading ? fontFamilies[heading] : undefined;
  const headingSize = get("heading_size");
  const tracking = get("tracking");
  const uppercase = get("uppercase");
  const align = get("align");
  const radius = pixel(get("radius"));
  const shadowX = pixel(get("shadow_x"));
  const shadowY = pixel(get("shadow_y"));
  const shadowBlur = pixel(get("shadow_blur"));
  const shadowColor = color(get("shadow_color"));
  const duration = get("duration_ms");
  const style = {
    ...parts.vars,
    "--direction-card-corners": get("card_corners")?.map(pixel).join(" "),
    ...(palette && {
      colorScheme: palette.dark ? "dark" : "light",
      backgroundColor: palette.paper,
      color: palette.ink,
      "--direction-surface": palette.surface,
      "--direction-on-surface": palette.onSurface,
      "--direction-muted-surface": palette.mutedSurface,
      "--direction-surface-control": palette.surfaceControl,
      "--direction-on-surface-control": palette.onSurfaceControl,
      "--direction-selection": palette.selection,
      "--direction-on-selection": palette.onSelection,
      "--module-error": errorInk(palette.paper),
      "--direction-surface-error": errorInk(palette.surface),
      "--direction-selection-error": errorInk(palette.selection),
      "--dock": palette.surface, "--ink": palette.ink, "--muted": palette.muted, "--paper": palette.paper,
      "--wash": palette.paper, "--selection": palette.selection,
      "--module-surface": palette.surface, "--module-accent": palette.control, "--module-on-accent": palette.onControl,
      "--module-banner": palette.surface, "--module-on-banner": palette.onSurface, "--module-on-selection": palette.onSelection,
      "--preview-background": palette.paper, "--preview-surface": palette.surface, "--preview-paper": palette.paper,
      "--preview-ink": palette.ink, "--preview-brand": palette.ink, "--preview-muted": palette.muted,
      "--preview-accent": palette.control, "--preview-on-accent": palette.onControl,
      "--preview-banner": palette.surface, "--preview-on-banner": palette.onSurface,
      "--preview-tonal": palette.selection, "--preview-on-tonal": palette.onSelection,
    }),
    ...(action && {
      "--direction-accent": action, "--direction-on-accent": palette?.onAccent ?? readableInk(action),
      "--sheet-art-background": "var(--direction-accent)", "--sheet-art-color": "var(--direction-on-accent)",
    }),
    ...(outline && { "--line": outline, "--form-line": outline, "--composer-line": outline, "--preview-line": outline }),
    ...(font && { fontFamily: font, "--module-body": font, "--preview-body-font": font }),
    ...(headingFont && { "--module-heading": headingFont, "--preview-heading-font": headingFont, "--sheet-font": headingFont }),
    ...(radius && { "--module-radius": radius, "--preview-radius": radius }),
    "--direction-weight": get("heading_weight"),
    "--direction-title": pixel(headingSize),
    "--direction-fluid-title": typeof headingSize === "number" && Number.isFinite(headingSize) ? `${headingSize / 3.4}cqi` : undefined,
    "--direction-tracking": typeof tracking === "number" && Number.isFinite(tracking) ? `${tracking / 100}em` : undefined,
    "--direction-case": uppercase == null ? undefined : uppercase ? "uppercase" : "none",
    "--direction-align": align,
    "--direction-copy-start": align && (align === "left" ? "0" : "auto"),
    "--direction-copy-end": align && (align === "right" ? "0" : "auto"),
    "--direction-stroke": pixel(get("stroke")),
    "--direction-button-radius": pixel(get("button_radius")),
    "--direction-gap": pixel(get("gap")),
    "--direction-padding": pixel(get("padding")),
    "--direction-form-gap": formGap,
    "--direction-form-padding": formPadding,
    "--direction-form-align": formAlign,
    "--direction-form-action-width": formActionWidth,
    "--direction-shadow": shadowColor || shadowX || shadowY || shadowBlur
      ? `${shadowX ?? 0} ${shadowY ?? "3px"} ${shadowBlur ?? 0} ${shadowColor ?? "var(--line, currentColor)"}` : undefined,
    "--direction-duration": typeof duration === "number" && Number.isFinite(duration) ? `${duration}ms` : undefined,
  } as CSSProperties;
  return { style, "data-composition": composition,
    "data-visual-direction": global ? "" : undefined, "data-visual-colors": palette ? "" : undefined,
    "data-visual-parts": parts.names, "data-visual-texture": get("texture"), "data-visual-rhythm": get("rhythm"),
    "data-visual-accent": action ? "" : undefined,
    "data-visual-catalog-action": get("catalog_action"),
    "data-visual-columns": get("columns"), "data-visual-enter": get("enter"), "data-visual-press": get("press"),
    "data-visual-form-design": formColumns || formAlign || formGap || formPadding || formSurface || formField ? "" : undefined,
    "data-visual-form-columns": formColumns, "data-visual-form-align": formAlign,
    "data-visual-form-padding": formPadding ? "" : undefined,
    "data-visual-form-surface": formSurface, "data-visual-form-field-style": formField };
}

export type VisualCard<Section extends string> = {
  section: Section;
  title: string;
  description?: string | null;
  tone?: "plain" | "accent";
};

export type VisualFormStep = { title: string; description?: string | null; fields: number };
export type HomeBlock = "intro" | "artwork" | "cards" | "sections" | "action";
export type ScreenBlock = "top" | "intro" | "body" | "artwork" | "module" | "bottom";
export type FormBlock = "fields" | "total" | "actions";
export type FieldOrder = readonly number[] | readonly string[];
export type VisualStyle = "editorial" | "gallery" | "poster";

export function hasVisualHome(design?: {
  home_blocks?: HomeBlock[] | null; home_artwork?: VisualArtwork | null; home_cards?: readonly unknown[] | null;
  primary_art?: VisualActionArt | null; spec?: object | null; frontend?: object | null;
}) {
  return Boolean(design?.frontend || design?.spec || design?.home_blocks?.length || design?.home_artwork ||
    design?.home_cards?.length || design?.primary_art);
}

function completeOrder<T>(order: readonly T[] | null | undefined, fallback: readonly T[]) {
  return [...new Set([...(order ?? []), ...fallback])];
}

export function orderedHomeBlocks(order?: readonly HomeBlock[] | null, sectionsFirst = false) {
  return completeOrder<HomeBlock>(order,
    sectionsFirst ? ["sections", "intro", "artwork", "cards"] : ["intro", "artwork", "cards", "sections"]);
}

export function orderedScreenBlocks(order?: readonly ScreenBlock[] | null) {
  return completeOrder<ScreenBlock>(order, ["top", "intro", "body", "artwork", "module", "bottom"]);
}

export function orderedFormBlocks(order?: readonly FormBlock[] | null) {
  return completeOrder<FormBlock>(order, ["fields", "total", "actions"]);
}

export function orderedFields<T extends { id: string; label?: string; showWhen?: { fieldId: string } | null }>(
  fields: readonly T[], order?: FieldOrder | null, page: readonly T[] = fields,
): T[] {
  if (!order?.length) return [...page];
  const kind = typeof order[0];
  if (kind !== "number" && kind !== "string") return [...page];
  const byLabel = new Map<string, string | null>();
  if (kind === "string") {
    for (const field of fields) {
      const label = field.label?.trim().toLocaleLowerCase("ru-RU");
      if (label) byLabel.set(label, byLabel.has(label) ? null : field.id);
    }
  }
  // Resolve the entire plan against the definition before reordering a page.
  // A stale index or an ambiguous name cannot partially apply the order.
  const planned = new Set<string>();
  for (const reference of order) {
    if (typeof reference !== kind) return [...page];
    const id = typeof reference === "number" ? fields[reference - 1]?.id
      : byLabel.get(reference.trim().toLocaleLowerCase("ru-RU"));
    if (!id || planned.has(id)) return [...page];
    planned.add(id);
  }
  const remaining = new Map(page.map(field => [field.id, field]));
  const result: T[] = [];
  function append(id: string) {
    const field = remaining.get(id);
    if (!field) return;
    remaining.delete(id);
    if (field.showWhen) append(field.showWhen.fieldId);
    result.push(field);
  }
  for (const id of planned) append(id);
  for (const field of page) append(field.id);
  return result;
}

function Drawing({ shapes, className, background }: {
  shapes: VisualArtwork["shapes"]; className: string; background?: string;
}) {
  return <svg aria-hidden="true" focusable="false" viewBox="0 0 320 160"
    className={className} style={{ backgroundColor: background }}>
    {shapes.map((shape, index) => {
      switch (shape.kind) {
        case "rect":
          return <rect key={index} x={shape.x} y={shape.y} width={shape.width}
            height={shape.height} rx={shape.radius} fill={shape.color} />;
        case "circle":
          return <circle key={index} cx={shape.x} cy={shape.y} r={shape.radius} fill={shape.color} />;
        case "line":
          return <polyline key={index} points={shape.points.map(point => point.join(",")).join(" ")}
            stroke={shape.color} strokeWidth={shape.width} strokeLinecap="round" strokeLinejoin="round" fill="none" />;
        case "path":
          return <path key={index} d={shape.d} fill={shape.color} />;
      }
    })}
  </svg>;
}

const visualImageUrl = /^https:\/\/yleum\.ru\/minio\/omnia-images\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\/[0-9a-f]{32}\.png(?![\s\S])/;
const visualImageKinds: ReadonlySet<VisualImage["kind"]> = new Set(["photo", "illustration", "cutout"]);

function trustedImage(image?: VisualImage | null) {
  return image && visualImageUrl.test(image.url) && visualImageKinds.has(image.kind) ? image : undefined;
}

function Graphic({ image, shapes, className, background }: {
  image?: VisualImage; shapes: VisualArtwork["shapes"]; className: string; background?: string;
}) {
  const drawing = <Drawing shapes={shapes} className={image ? styles.imageFallback : className} background={background} />;
  return image ? <InterfaceImage key={image.url} image={image} className={className}>{drawing}</InterfaceImage> : drawing;
}

export function Artwork({ art }: { art: VisualArtwork }) {
  return <Graphic image={trustedImage(art.image)} shapes={art.shapes} className={styles.artwork} background={art.background} />;
}

// The module owns the live heading and actions. Art is purely decorative,
// including while the image loads or if the original asset becomes unavailable.
export function FeatureHeading({ art, children }: { art: VisualArtwork; children: ReactNode }) {
  return <div className={styles.feature} data-visual-feature="">
    <div className={styles.featureMedia} aria-hidden="true"><Artwork art={art} /></div>
    <div className={styles.featureCopy}>{children}</div>
  </div>;
}

export function VisualComponents({ items, slot }: {
  items?: readonly VisualComponent[] | null; slot: VisualComponent["slot"];
}) {
  const components = items?.filter(item => item.slot === slot);
  if (!components?.length) return null;
  return <div className={styles.componentSlot} data-visual-slot={slot}>
    {components.map(({ title, caption, eyebrow, artwork, art_position, background, ink, align, span, radius, tilt }, index) => {
      const foreground = color(ink);
      const panel = color(background) ?? (foreground && backgroundForInk(foreground));
      const style = {
        "--component-background": panel,
        "--component-ink": panel ? readableInk(panel, foreground) : undefined,
        "--component-align": align ?? undefined,
        "--component-radius": pixel(radius),
        "--component-tilt": typeof tilt === "number" && tilt !== 0 ? `${tilt}deg` : undefined,
      } as CSSProperties;
      return <article className={styles.component} key={index} data-span={span ?? 2} data-tilted={tilt ? "" : undefined} style={style}>
        <div className={styles.componentBody} data-art-position={artwork ? art_position ?? "top" : undefined}>
          {artwork && <div className={styles.componentMedia}><Artwork art={artwork} /></div>}
          <div className={styles.componentCopy}>
            {eyebrow && <p className={styles.componentEyebrow}>{eyebrow}</p>}
            <h2>{title}</h2>
            {caption && <p>{caption}</p>}
          </div>
        </div>
      </article>;
    })}
  </div>;
}

function actionMotionStyle({ rotate, rise, scale, duration_ms }: NonNullable<VisualActionArt["motion"]>, aspect: number): CSSProperties {
  // Reserve space around the graphic so rotation and lift leave the label clear.
  const angle = Math.abs(rotate) * Math.PI / 180;
  const widthRatio = Math.max(1, scale * (Math.cos(angle) + Math.sin(angle) / aspect));
  const heightRatio = Math.max(1, scale * (Math.cos(angle) + aspect * Math.sin(angle)));
  return {
    "--action-turn": `${rotate}deg`,
    "--action-rise": `${rise}px`,
    "--action-scale": scale,
    "--action-duration": `${duration_ms}ms`,
    "--action-width-ratio": widthRatio,
    "--action-aspect": aspect * widthRatio / heightRatio,
    "--action-gap": `${Math.abs(rise)}px`,
  } as CSSProperties;
}

export function ActionArt({ art, label }: { art: VisualActionArt; label: ReactNode }) {
  const { motion } = art;
  const image = trustedImage(art.image);
  return <span className={styles.actionArt} data-action-art="" data-motion={motion ? "" : undefined}
    style={motion ? actionMotionStyle(motion, image ? 16 / 9 : 2) : undefined}>
    <span className={styles.actionStage} data-image={image ? "" : undefined}>
      <Graphic image={image} shapes={art.shapes} className={styles.actionDrawing} />
    </span>
    <span className={styles.actionLabel}>{label}</span>
  </span>;
}

export function VisualCards<Section extends string>({ cards, render }: {
  cards: readonly VisualCard<Section>[]; render: (card: VisualCard<Section>, content: ReactNode) => ReactNode;
}) {
  if (!cards.length) return null;
  return <ul className={styles.cards}>{cards.map(card => <li key={card.section} data-tone={card.tone ?? "plain"}>
    {render(card, <><strong>{card.title}</strong>{card.description && <span>{card.description}</span>}</>)}
  </li>)}</ul>;
}

export function formPages<T extends { id: string }>(
  fields: T[], visible: T[], plan?: VisualFormStep[] | null,
): Array<{ fields: T[]; title?: string; description?: string | null }> {
  if (!plan?.length) {
    return Array.from({ length: Math.max(1, Math.ceil(visible.length / 3)) }, (_, index) =>
      ({ fields: visible.slice(index * 3, index * 3 + 3) }));
  }
  const allowed = new Set(visible.map(field => field.id));
  let offset = 0;
  const pages = plan.flatMap(({ fields: size, title, description }, index) => {
    // The last step takes any new fields added to the form after the design.
    const end = index === plan.length - 1 ? fields.length : offset + size;
    const group = fields.slice(offset, end).filter(field => allowed.has(field.id));
    offset = end;
    return group.length ? [{ title, description, fields: group }] : [];
  });
  return pages.length ? pages : [{ fields: [] }];
}
