import { createElement, Fragment, type ReactNode } from "react";

// The server compiles a JSX file. Neither preview nor installed app loads a
// compiler, executes model code or spreads model attributes on a DOM node.
type ElementNode = {
  tag: string; className?: string; to?: string; d?: string; children: (ElementNode | { text: string })[];
};
export type Frontend = {
  jsx: string; css: string;
  compiled: {
    scope: string; root: ElementNode; slots: string[]; links: string[];
    rules: { selector: string; body: string }[];
  };
};
const tags = new Set("div section article header footer h1 h2 h3 h4 p span strong em b small br".split(" "));
const slots = new Map([
  ["Artwork", "artwork"], ["Action", "action"], ["Intro", "intro"], ["Module", "module"],
  ["Cards", "cards"], ["Sections", "sections"], ["Name", "name"], ["Price", "price"],
  ["Photo", "photo"], ["Description", "description"], ["Buy", "buy"],
]);
type Blocks = Partial<Record<"artwork" | "action" | "intro" | "module" | "cards" | "sections" |
  "name" | "price" | "photo" | "description" | "buy", ReactNode>>;
type Props = {
  source: Frontend;
  blocks: Blocks;
  destination?: (section: string) => string | (() => void) | undefined;
  styles?: boolean;
};
const selector = /^\.[A-Za-z][\w-]{0,39}(?: +(?:button|a|img|input|textarea|select|strong|small|svg))?(?::(?:hover|active|focus-visible|disabled|focus-within))?$/;
const value = /^[a-zA-Z0-9 .,#%()+*/'"\-]{1,300}$/;
const functions = new Set(["rgb", "rgba", "hsl", "hsla", "linear-gradient", "radial-gradient", "conic-gradient",
  "repeating-linear-gradient", "min", "max", "clamp", "calc", "repeat", "minmax", "fit-content"]);

function localDeclaration(line: string) {
  const [prop, content, ...extra] = line.split(":");
  if (extra.length || !/^[a-z][a-z-]*$/.test(prop) || !content || !value.test(content) ||
    content.includes("/*") || content.includes("*/")) return false;
  return [...content.matchAll(/([\w-]+)\s*\(/g)].every(match => functions.has(match[1].toLowerCase()));
}

export function isFrontend(value: unknown): value is Frontend {
  const src = value as Frontend | undefined;
  const program = src?.compiled;
  return typeof src?.jsx === "string" && typeof src.css === "string" && !!program?.root &&
    /^[a-f0-9]{16}$/.test(program.scope) && Array.isArray(program.rules) && program.rules.length <= 96 &&
    program.rules.every(rule => selector.test(rule?.selector) && typeof rule?.body === "string" &&
      rule.body.split(";").every(localDeclaration));
}

function scopedStyles(source: Frontend) {
  const { scope, rules } = source.compiled;
  const area = '[data-yleum-ui="' + scope + '"]';
  const base = area + "{min-width:0;isolation:isolate;contain:paint;overflow-wrap:anywhere}" +
    area + " [data-go]{display:inline-flex;align-items:center;cursor:pointer;background:none;border:0;" +
    "padding:0;color:inherit;font:inherit;text-decoration:none;text-align:inherit}" +
    area + " [data-field=name] :is(a,button){background:none;border:0;padding:0;color:inherit;" +
    "font:inherit;text-align:inherit;text-decoration:none;cursor:pointer}";
  return base + rules.map(({ selector, body }) =>
    area + area + " .yu-" + scope + "-" + selector.slice(1) + "{" + body + "}").join("");
}

export function ReactFrontend({ source, blocks, destination, styles = true }: Props) {
  if (styles && !isFrontend(source)) return <>{blocks.module ?? blocks.action ?? null}</>;
  const { scope, root } = source.compiled;
  function render(node: ElementNode | { text: string }, index: number): ReactNode {
    if ("text" in node) return node.text;
    const { tag, children } = node;
    const className = node.className?.split(/\s+/).map(c => "yu-" + scope + "-" + c).join(" ");
    const props = { key: index, className };
    if (tag === "br") return createElement("br", props);
    if (tag === "Icon") return createElement("svg", {
      ...props, viewBox: "0 0 24 24", width: 24, height: 24, fill: "currentColor", "aria-hidden": true,
    }, <path d={node.d} />);
    if (tags.has(tag)) return createElement(tag, props, children.map(render));
    if (tag === "Go") {
      const to = node.to && destination?.(node.to);
      if (!to) return null;
      return typeof to === "string"
        ? createElement("a", { ...props, "data-go": "", href: to }, children.map(render))
        : createElement("button", { ...props, "data-go": "", type: "button", onClick: to }, children.map(render));
    }
    const name = slots.get(tag) as keyof Blocks | undefined;
    const block = name && blocks[name];
    if (block == null || block === false) return null;
    if (!className && !["Name", "Photo", "Description", "Price", "Buy"].includes(tag)) {
      return <Fragment key={index}>{block}</Fragment>;
    }
    return createElement(["Name", "Description", "Price"].includes(tag) ? "span" : "div",
      { ...props, "data-field": name }, block);
  }
  return <div data-yleum-ui={scope}>
    {styles && <style>{scopedStyles(source)}</style>}
    {render(root, 0)}
  </div>;
}

export function FrontendList<T extends { id: string }>({ source, columns, items, fields }: {
  source: Frontend; columns?: 1 | 2 | null; items: readonly T[]; fields: (item: T) => Blocks;
}) {
  return <ul data-yleum-items="" style={{
    display: "grid", gridTemplateColumns: columns === 2 ? "repeat(2,minmax(0,1fr))" : "minmax(0,1fr)",
    padding: 0, margin: 0, listStyle: "none", gap: "var(--direction-gap, 12px)",
  }}>
    {items.map((item, index) => <li key={item.id} style={{ minWidth: 0 }}>
      <ReactFrontend source={source} blocks={fields(item)} styles={index === 0} />
    </li>)}
  </ul>;
}
