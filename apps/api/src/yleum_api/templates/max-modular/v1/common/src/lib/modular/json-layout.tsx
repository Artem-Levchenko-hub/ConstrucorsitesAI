import { schema } from "@json-render/react/schema";
import { renderSpec, type ServerComponents } from "@json-render/react/server";
import { Children, type CSSProperties, type ReactNode } from "react";
import { z } from "zod4";
import { partAppearance, readableGradient } from "./interface-visual";
import styles from "./json-layout.module.css";

const px = (min: number, max: number) => z.int().min(min).max(max);
const color = z.string().regex(/^#[0-9a-f]{6}$/i);
const hex = color.nullish();
const radius = px(0, 40);
const align = z.enum(["left", "center", "right"]).optional();
const path = z.string().trim().min(4).max(900).regex(/^[Mm][MmLlHhVvCcSsQqTtAaZz0-9., +\-]*$/);
const style = z.strictObject({
  fill: hex, ink: hex, outline: hex,
  stroke: px(0, 5).nullish(), edge: z.enum(["solid", "dashed", "dotted", "double"]).nullish(),
  corners: z.tuple([radius, radius, radius, radius]).nullish(),
  font: z.enum(["sans", "serif", "mono", "condensed", "rounded", "display"]).nullish(),
  weight: px(400, 1000).nullish(), size: px(12, 64).nullish(), tracking: px(-5, 15).nullish(),
  padding: px(0, 40).nullish(), gap: px(0, 48).nullish(),
  width: px(25, 100).nullish(), anchor: align.nullable(), height: px(0, 400).nullish(),
  valign: z.enum(["top", "center", "bottom"]).nullish(), pill: z.boolean().nullish(),
  fade: hex, angle: px(0, 360).nullish(),
  shadow: z.strictObject({ x: px(-12, 12), y: px(-12, 12), blur: px(0, 32), color }).nullish(),
  art: z.array(z.strictObject({ kind: z.literal("path"), d: path, color })).min(1).max(8).nullish(),
}).nullish();
const gap = z.enum(["tight", "normal", "airy"]).optional();
const stack = z.strictObject({ style, gap, surface: z.enum(["plain", "card", "tint"]).optional() });
const grid = z.strictObject({ style, gap, split: px(25, 75).nullish() });
const unit = px(1, 12);
const canvas = z.strictObject({
  style, row_height: px(16, 80).optional(),
  cells: z.array(z.tuple([unit, unit, px(3, 12), unit])).min(1).max(12),
});
const text = z.strictObject({
  style,
  value: z.string().trim().min(1).max(160),
  variant: z.enum(["heading", "body", "caption"]).optional(),
  align,
});
const icon = z.strictObject({
  d: path,
  size: px(12, 96).optional(), color: hex, stroke: px(0, 5).optional(), align,
});
const link = z.strictObject({
  style,
  section: z.string().regex(/^[a-z_]{1,32}$/),
  label: z.string().trim().min(1).max(60),
  tone: z.enum(["plain", "accent", "outline", "bare"]).optional(),
});
const homeSlots = ["intro", "artwork", "cards", "sections", "action"] as const;
const screenSlots = ["top", "intro", "body", "artwork", "module", "bottom"] as const;
const slot = z.strictObject({ name: z.enum([...homeSlots, ...screenSlots]) });

const catalog = schema.createCatalog({
  components: {
    Stack: { props: stack, slots: ["default"] },
    Grid: { props: grid, slots: ["default"] },
    Canvas: { props: canvas, slots: ["default"] },
    Text: { props: text },
    Icon: { props: icon },
    Link: { props: link, slots: ["default"] },
    Slot: { props: slot },
  },
  actions: {},
});

// Only the presentation subset of json-render is accepted. The app supplies
// the live nodes and resolves links against the current actor's destinations.
const id = z.string().regex(/^[a-zA-Z][a-zA-Z0-9_-]{0,31}$/);
const leaf = z.array(id).max(0).optional();
const element = z.discriminatedUnion("type", [
  z.strictObject({ type: z.literal("Stack"), props: stack, children: z.array(id).min(1).max(31) }),
  z.strictObject({ type: z.literal("Grid"), props: grid, children: z.array(id).min(2).max(8) }),
  z.strictObject({ type: z.literal("Canvas"), props: canvas, children: z.array(id).min(1).max(12) }),
  z.strictObject({ type: z.literal("Text"), props: text, children: leaf }),
  z.strictObject({ type: z.literal("Icon"), props: icon, children: leaf }),
  z.strictObject({ type: z.literal("Link"), props: link, children: z.array(id).max(31).optional() }),
  z.strictObject({ type: z.literal("Slot"), props: slot, children: leaf }),
]);
const layout = z.strictObject({ root: id, elements: z.record(id, element) });
export type LayoutSpec = z.infer<typeof layout>;
export type LayoutBindings = Pick<ServerComponents<typeof catalog>, "Slot" | "Link">;

function validCells(cells: z.infer<typeof canvas>["cells"], count: number) {
  if (cells.length !== count) return false;
  const occupied = new Set<number>();
  for (const [x, y, width, height] of cells) {
    if (x + width > 13 || y + height > 13) return false;
    for (let row = y; row < y + height; row++) {
      for (let col = x; col < x + width; col++) {
        const key = row * 12 + col;
        if (occupied.has(key)) return false;
        occupied.add(key);
      }
    }
  }
  return true;
}

export function readLayout(source: unknown, scope: "home" | "screen"): LayoutSpec | null {
  if (source == null) return null;
  const result = layout.safeParse(source);
  if (!result.success) return null;
  const { root, elements } = result.data;
  const count = Object.keys(elements).length;
  if (count > 32 || elements[root]?.type !== "Stack") return null;
  const seen = new Set<string>();
  const names = new Set<string>();
  const allowed = new Set<string>(scope === "home" ? homeSlots : screenSlots);
  let hasLink = false;
  function visit(key: string, depth: number, grid?: "Grid" | "Canvas", inLink = false): boolean {
    if (depth > 5 || seen.has(key) || !Object.hasOwn(elements, key)) return false;
    seen.add(key);
    const node = elements[key];
    if (node.type === "Link") {
      if (inLink) return false;
      hasLink = true;
    }
    if (node.type === "Slot") {
      if (!allowed.has(node.props.name) || names.has(node.props.name)) return false;
      names.add(node.props.name);
    }
    const container = node.type === "Grid" || node.type === "Canvas" ? node.type : undefined;
    if (grid && container) return false;
    if (node.type === "Canvas" && !validCells(node.props.cells, node.children.length)) return false;
    if ((grid || inLink) && node.type === "Slot" && node.props.name !== "artwork" &&
        !(grid === "Canvas" && !inLink && node.props.name === "action")) return false;
    return !node.children || node.children.every(child =>
      visit(child, depth + 1, grid ?? container, inLink || node.type === "Link"));
  }
  if (!visit(root, 1) || seen.size !== count) return null;
  const actionable = scope === "home" ? hasLink || names.has("action") : names.has("module");
  return actionable ? result.data : null;
}

type LocalStyle = z.infer<typeof style>;

function localStyle(value: LocalStyle, interactive = false): CSSProperties | undefined {
  if (!value) return;
  const part = partAppearance(value);
  const { shadow, width, anchor, height, valign, fade } = value;
  return {
    backgroundColor: part.fill,
    backgroundImage: part.fill && fade && part.ink
      ? readableGradient(part.fill, fade, part.ink, value.angle ?? undefined) : undefined,
    color: part.ink, border: part.border, borderRadius: value.pill ? "999px" : part.radius,
    boxShadow: shadow ? `${shadow.x}px ${shadow.y}px ${shadow.blur}px ${shadow.color}` : undefined,
    width: width ? `clamp(min(100%, 44px), ${width}%, 100%)` : undefined,
    justifySelf: anchor ?? undefined,
    minHeight: height == null ? undefined : Math.max(interactive ? 44 : 0, height),
    alignContent: valign === "top" ? "start" : valign === "bottom" ? "end" : valign ?? undefined,
    isolation: value.art ? "isolate" : undefined, position: value.art ? "relative" : undefined,
    fontFamily: part.font, fontWeight: part.weight, fontSize: value.size ?? undefined,
    letterSpacing: value.tracking == null ? undefined : `${value.tracking / 100}em`,
    padding: value.padding == null ? undefined : `min(${value.padding}px, 9%)`,
    gap: value.gap ?? undefined,
  };
}

function Pattern({ art }: { art: NonNullable<LocalStyle>["art"] }) {
  if (!art) return null;
  return <svg className={styles.pattern} viewBox="0 0 320 160" preserveAspectRatio="none"
    aria-hidden="true" focusable="false">
    {art.map(({ d, color }, index) => <path key={index} d={d} fill={color} />)}
  </svg>;
}

const components: Omit<ServerComponents<typeof catalog>, keyof LayoutBindings> = {
  Stack: ({ props, children }) =>
    <div className={styles.stack} data-json-layout="stack" data-gap={props.gap} data-surface={props.surface}
      style={localStyle(props.style)}>
      <Pattern art={props.style?.art} />
      {children}
    </div>,
  Grid: ({ props, children }) => {
    const split = props.split;
    const css = {
      ...localStyle(props.style),
      "--tracks": split == null ? undefined : `minmax(25%, ${split}fr) minmax(25%, ${100 - split}fr)`,
    } as CSSProperties;
    return <div className={styles.grid} data-json-layout="grid" data-gap={props.gap}
      data-split={split} style={css}>
      <Pattern art={props.style?.art} />
      {Children.map(children, child => <div className={styles.column}>{child}</div>)}
    </div>;
  },
  Canvas: ({ props, children }) => {
    const { gap, ...appearance } = localStyle(props.style) ?? {};
    const css = {
      "--row": `${props.row_height ?? 32}px`,
      rowGap: gap, columnGap: `min(1.5%, ${gap ?? 8}px)`,
    } as CSSProperties;
    return <div className={styles.canvas} data-json-layout="canvas" style={appearance}>
      <Pattern art={props.style?.art} />
      <div className={styles.tracks} style={css}>
        {Children.map(children, (child, index) => {
          const [x, y, width, height] = props.cells[index];
          const cell = { "--cell-col": `${x} / span ${width}`, "--cell-row": `${y} / span ${height}` } as CSSProperties;
          return <div className={styles.cell} style={cell}>{child}</div>;
        })}
      </div>
    </div>;
  },
  Text: ({ props }) => {
    const heading = props.variant === "heading";
    const Tag = heading ? "h2" : "p";
    const { fontSize, ...appearance } = localStyle(props.style) ?? {};
    const longest = heading ? Math.max(...props.value.split(/\s+/).map(word => word.length)) : 0;
    const css = {
      ...appearance, textAlign: props.align, fontSize: heading ? undefined : fontSize,
      "--fit-word": longest ? `${Math.round(120 / longest)}cqi` : undefined,
      "--copy-size": heading && props.style?.size != null ? `${props.style.size}px` : undefined,
    } as CSSProperties;
    return <Tag className={styles.copy} data-variant={props.variant}
      style={css}>
      <Pattern art={props.style?.art} />{props.value}
    </Tag>;
  },
  Icon: ({ props: { d, size = 24, color, stroke = 2, align } }) =>
    <svg aria-hidden="true" focusable="false" width={size} height={size} viewBox="0 0 24 24"
      style={{ justifySelf: align ?? "start", color: color ?? undefined, maxWidth: "100%" }}
      fill={stroke ? "none" : "currentColor"} stroke={stroke ? "currentColor" : "none"}
      strokeWidth={stroke} strokeLinejoin="round" strokeLinecap="round">
      <path d={d} />
    </svg>,
};

type SlotName = z.infer<typeof slot>["name"];

// Lift saved block orders into the same registry. A transparent root keeps
// selectors and form boundaries of existing mini-apps intact.
export function renderLayout(spec: LayoutSpec | null, order: readonly SlotName[], bindings: LayoutBindings) {
  const registry = { ...components, ...bindings };
  if (!spec) {
    const elements: LayoutSpec["elements"] = { root: { type: "Stack", props: {}, children: [...order] } };
    for (const name of order) elements[name] = { type: "Slot", props: { name } };
    spec = { root: "root", elements };
    registry.Stack = TransparentStack;
  }
  return renderSpec(spec, { catalog, components: registry, maxDepth: 5, maxNodes: 32 });
}

const TransparentStack: ServerComponents<typeof catalog>["Stack"] = ({ children }) => <>{children}</>;

export function LayoutLink({ label, tone, href, onClick, style, children }: z.infer<typeof link> & {
  href?: string; onClick?: () => void; children?: ReactNode;
}) {
  const composed = Children.count(children) > 0;
  const custom = composed || tone === "bare";
  const content = <><Pattern art={style?.art} />
    {composed ? children : <>{label}{!custom && <span aria-hidden="true">→</span>}</>}
  </>;
  const appearance = {
    className: custom ? styles.target : styles.link,
    "aria-label": composed ? label : undefined,
    "data-tone": tone, style: localStyle(style, true),
  };
  return href
    ? <a href={href} {...appearance}>{content}</a>
    : <button type="button" onClick={onClick} {...appearance}>{content}</button>;
}
