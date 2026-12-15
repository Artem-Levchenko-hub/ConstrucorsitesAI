import { schema } from "@json-render/react/schema";
import { renderSpec, type ServerComponents } from "@json-render/react/server";
import { z } from "zod4";
import styles from "./json-layout.module.css";

const gap = z.enum(["tight", "normal", "airy"]).optional();
const stack = z.strictObject({ gap, surface: z.enum(["plain", "card", "tint"]).optional() });
const grid = z.strictObject({ gap });
const text = z.strictObject({
  value: z.string().trim().min(1).max(160),
  variant: z.enum(["heading", "body", "caption"]).optional(),
  align: z.enum(["left", "center", "right"]).optional(),
});
const link = z.strictObject({
  section: z.string().regex(/^[a-z_]{1,32}$/),
  label: z.string().trim().min(1).max(60),
  tone: z.enum(["plain", "accent", "outline"]).optional(),
});
const homeSlots = ["intro", "artwork", "cards", "sections", "action"] as const;
const screenSlots = ["top", "intro", "body", "artwork", "module", "bottom"] as const;
const slot = z.strictObject({ name: z.enum([...homeSlots, ...screenSlots]) });

const catalog = schema.createCatalog({
  components: {
    Stack: { props: stack, slots: ["default"] },
    Grid: { props: grid, slots: ["default"] },
    Text: { props: text },
    Link: { props: link },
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
  z.strictObject({ type: z.literal("Text"), props: text, children: leaf }),
  z.strictObject({ type: z.literal("Link"), props: link, children: leaf }),
  z.strictObject({ type: z.literal("Slot"), props: slot, children: leaf }),
]);
const layout = z.strictObject({ root: id, elements: z.record(id, element) });
export type LayoutSpec = z.infer<typeof layout>;
export type LayoutBindings = Pick<ServerComponents<typeof catalog>, "Slot" | "Link">;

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
  function visit(key: string, depth: number): boolean {
    if (depth > 5 || seen.has(key) || !Object.hasOwn(elements, key)) return false;
    seen.add(key);
    const node = elements[key];
    if (node.type === "Slot") {
      if (!allowed.has(node.props.name) || names.has(node.props.name)) return false;
      names.add(node.props.name);
    }
    if (node.type === "Grid" && node.children.some(child =>
      elements[child]?.type !== "Text" && elements[child]?.type !== "Link")) return false;
    return !node.children || node.children.every(child => visit(child, depth + 1));
  }
  return visit(root, 1) && seen.size === count && names.has(scope === "home" ? "action" : "module")
    ? result.data : null;
}

const components: Omit<ServerComponents<typeof catalog>, keyof LayoutBindings> = {
  Stack: ({ props, children }) =>
    <div className={styles.stack} data-json-layout="stack" data-gap={props.gap} data-surface={props.surface}>
      {children}
    </div>,
  Grid: ({ props, children }) =>
    <div className={styles.grid} data-json-layout="grid" data-gap={props.gap}>{children}</div>,
  Text: ({ props }) => {
    const Tag = props.variant === "heading" ? "h2" : "p";
    return <Tag className={styles.copy} data-variant={props.variant} style={{ textAlign: props.align }}>
      {props.value}
    </Tag>;
  },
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

export function LayoutLink({ label, tone, href, onClick }: z.infer<typeof link> & {
  href?: string; onClick?: () => void;
}) {
  const content = <>{label}<span aria-hidden="true">→</span></>;
  return href
    ? <a href={href} className={styles.link} data-tone={tone}>{content}</a>
    : <button type="button" onClick={onClick} className={styles.link} data-tone={tone}>{content}</button>;
}
