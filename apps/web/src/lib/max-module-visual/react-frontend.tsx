import { createElement, Fragment, type ReactNode } from "react";

// The server compiles a JSX file. Neither preview nor installed app loads a
// compiler, executes model code or spreads model attributes on a DOM node.
type ElementNode = {
  tag: string; className?: string; "aria-label"?: string; to?: string; d?: string; children: (ElementNode | { text: string })[];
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
  "name" | "price" | "photo" | "description", ReactNode>> & {
  buy?: (label?: ReactNode) => ReactNode;
};
type Props = {
  source: Frontend;
  blocks: Blocks;
  destination?: (section: string) => string | (() => void) | undefined;
  styles?: boolean;
  active?: string;
};
const hook = "\\[data-(?:items|item|categories|category|selected|add|stepper|minus|count|plus|go|visual-card|visual-list|visual-primary)\\]";
const state = ":(?:hover|active|focus|focus-visible|disabled|focus-within|first-child|last-child|only-child|nth-child\\((?:odd|even|[1-9][0-9]?)\\))";
const target = "(?:\\.[A-Za-z][\\w-]{0,39}|" + hook + ")";
const element = [...tags, "button", "a", "img", "input", "textarea", "select", "svg", "path", "ul", "ol", "li"].join("|");
const compound = new RegExp("^(?:" + element + "|" + target + ")(?:" + target + "|" + state +
  "|:not\\((?:" + hook + "|" + state + ")\\)){0,4}$");

function localSelector(selector: string) {
  if (typeof selector !== "string" || selector.length > 320 || !selector.startsWith(".")) return false;
  const parts = selector.split(/ *[>+~] *| +/);
  return parts.length <= 6 && parts.every(part => compound.test(part));
}

const properties = new Set(`display flex flex-flow flex-shrink flex-grow flex-direction flex-wrap flex-basis
align-items align-self align-content justify-content justify-items justify-self place-items
grid-template-columns grid-template-rows grid-auto-flow grid-column grid-row gap row-gap column-gap
grid-auto-columns grid-auto-rows place-content place-self
width max-width min-width height min-height max-height aspect-ratio object-fit object-position box-sizing
margin margin-top margin-bottom margin-left margin-right margin-inline margin-block
padding padding-top padding-bottom padding-left padding-right padding-inline padding-block
border border-width border-color border-style border-radius border-bottom border-top border-left
border-right border-bottom-left-radius border-bottom-right-radius border-top-left-radius
border-top-right-radius outline outline-offset box-shadow text-shadow background background-color
background-image background-size background-position background-repeat color font-family font-size
font-weight font-style line-height letter-spacing word-spacing text-align text-transform
text-decoration text-decoration-color text-underline-offset text-wrap overflow-wrap hyphens
vertical-align font-variant-numeric cursor border-inline border-block border-inline-start
border-inline-end border-block-start border-block-end background-origin background-clip
text-decoration-thickness text-decoration-style fill stroke stroke-width stroke-linecap stroke-linejoin`.split(/\s+/));
const displays = new Set(["flex", "inline-flex", "grid", "inline-grid", "block", "inline", "inline-block"]);
const value = /^[a-zA-Z0-9 .,#%()+*/'"\-]{1,300}$/;
const functions = new Set(["rgb", "rgba", "hsl", "hsla", "linear-gradient", "radial-gradient", "conic-gradient",
  "repeating-linear-gradient", "min", "max", "clamp", "calc", "repeat", "minmax", "fit-content"]);

const transition = /^(transform|color|background-color|border-color|box-shadow|fill|stroke) +([4-9]\d|[12]\d\d|3[0-5]\d|360)ms( +(linear|ease|ease-in|ease-out|ease-in-out))?$/;
const transform = /^(scale\((0?\.9\d?|1(\.0\d?)?)\)|translate[XY]\(-?[0-6]px\)|rotate\(-?[0-8]deg\))$/;

function localDeclaration(line: string, selector: string) {
  const [prop, content, ...extra] = line.split(":");
  if (extra.length || !content) return false;
  if (prop === "transform") return /:(?:active|hover|focus)|\[data-selected\]/.test(selector) && transform.test(content);
  if (prop === "transition") {
    const parts = content.split(",");
    return parts.length <= 4 && parts.every(part => transition.test(part.trim()));
  }
  if (!properties.has(prop) || (prop === "display" && !displays.has(content)) || !value.test(content) ||
    content.includes("/*") || content.includes("*/")) return false;
  return [...content.matchAll(/([\w-]+)\s*\(/g)].every(match => functions.has(match[1].toLowerCase()));
}

export function isFrontend(value: unknown): value is Frontend {
  const src = value as Frontend | undefined;
  const program = src?.compiled;
  return typeof src?.jsx === "string" && typeof src.css === "string" && !!program?.root &&
    /^[a-f0-9]{16}$/.test(program.scope) && Array.isArray(program.slots) &&
    Array.isArray(program.rules) && program.rules.length <= 96 &&
    program.rules.every(rule => localSelector(rule?.selector) && typeof rule?.body === "string" &&
      rule.body.split(";").every((line: string) => localDeclaration(line, rule.selector)));
}

// Only validated declarations enter these layers. With important rules the first layer
// wins, so a card can override a general screen rule, even inside an older theme.
// Hosts keep their existing defaults for controls the designer did not customise.
function important(body: string) {
  return body.split(";").map(line => line + "!important").join(";");
}

function scopedStyles(source: Frontend, navigation: boolean) {
  const { scope, rules, slots } = source.compiled;
  const area = '[data-yleum-ui="' + scope + '"]';
  const layer = slots.includes("Buy") ? "yleumItem" : "yleumScreen";
  const control = "appearance:none;cursor:pointer;background:none;border:0;border-radius:0;" +
    "box-shadow:none;padding:0;color:inherit;font:inherit;text-decoration:none;text-align:inherit";
  const base = area + "{min-width:0;isolation:isolate;contain:paint;overflow-wrap:anywhere}" +
    area + " [data-go]{" + important(control + ";display:inline-flex;align-items:center") + "}" +
    area + " :is([data-field=name],[data-field=photo]) :is(a,button){" + important(control) + "}" +
    // Neither the preview's quantity span nor the app's submit form should
    // force the add button into a flex/grid cell or add space of its own.
    area + " [data-field=buy] > :is(form,[data-visual-quantity]:not([data-stepper]))" +
      "{display:contents!important}" +
    area + " [data-custom-add]{" + important(control + ";display:inline-flex;align-items:center;" +
      "justify-content:center;min-height:44px;min-width:44px") + "}";
  const dock = navigation ? area + "{width:100%;flex:1 1 auto}" +
    area + " [data-go]{" + important("min-height:44px;min-width:0;justify-content:center;line-height:1.2") + "}" +
    area + " [data-go] svg{width:24px!important;height:24px!important}" : "";
  const local = rules.map(({ selector, body }) => {
    const target = area + " " + selector.replaceAll(".", ".yu-" + scope + "-") +
      ":where(:not([hidden],input[type=hidden]))";
    const motion: string[] = [], rest: string[] = [];
    for (const line of body.split(";")) (/^(transition|transform):/.test(line) ? motion : rest).push(line);
    const block = (lines: string[]) => target + "{" + important(lines.join(";")) + "}";
    return (rest.length ? block(rest) : "") + (motion.length ?
      "@media (prefers-reduced-motion:no-preference){" + block(motion) + "}" : "");
  }).join("");
  return "@layer yleumItem,yleumScreen,yleumBase;@layer yleumBase{" + base + dock + "}@layer " + layer + "{" + local + "}";
}

export function ReactFrontend({ source, blocks, destination, styles = true, active }: Props) {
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
      const selected = active && active === node.to;
      const link = { ...props, "data-go": "", "aria-label": node["aria-label"],
        "data-selected": selected ? "" : undefined, "aria-current": selected ? "page" : undefined };
      const to = node.to && destination?.(node.to);
      if (!to) return null;
      return typeof to === "string"
        ? createElement("a", { ...link, href: to }, children.map(render))
        : createElement("button", { ...link, type: "button", onClick: to }, children.map(render));
    }
    const name = slots.get(tag) as keyof Blocks | undefined;
    const block = name === "buy"
      ? blocks.buy?.(children.length ? children.map(render) : undefined)
      : name && blocks[name];
    if (block == null || block === false) return null;
    if (!className && !["Name", "Photo", "Description", "Price", "Buy"].includes(tag)) {
      return <Fragment key={index}>{block}</Fragment>;
    }
    return createElement(["Name", "Description", "Price"].includes(tag) ? "span" : "div",
      { ...props, "data-field": name }, block);
  }
  return <div data-yleum-ui={scope}>
    {styles && <style>{scopedStyles(source, active !== undefined)}</style>}
    {render(root, 0)}
  </div>;
}

export function FrontendList<T extends { id: string }>({ source, columns, items, fields }: {
  source: Frontend; columns?: 1 | 2 | null; items: readonly T[]; fields: (item: T) => Blocks;
}) {
  return <ul data-yleum-items="" data-items="" style={{
    display: "grid", gridTemplateColumns: columns === 2 ? "repeat(2,minmax(0,1fr))" : "minmax(0,1fr)",
    padding: 0, margin: 0, listStyle: "none", gap: "var(--direction-gap, 12px)",
  }}>
    {items.map((item, index) => <li key={item.id} data-item="" style={{ minWidth: 0 }}>
      <ReactFrontend source={source} blocks={fields(item)} styles={index === 0} />
    </li>)}
  </ul>;
}
