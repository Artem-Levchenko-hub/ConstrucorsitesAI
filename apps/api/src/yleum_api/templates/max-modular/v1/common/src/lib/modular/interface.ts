import { z } from "zod";
import { isFrontend, type Frontend } from "./react-frontend";
import { readLayout } from "./json-layout";
import { moduleSectionIds, type Destination } from "./navigation";

const sections = ["team", ...moduleSectionIds] as const;
const section = z.enum(sections);
const requiredTitle = z.string().trim().min(1).max(60);
const title = requiredTitle.nullish();
const description = z.string().trim().min(1).max(160).nullable().optional();
// Count Unicode characters as the server does, including emoji outside the BMP.
const homeCopy = (limit: number) => z.string().trim().min(1)
  .refine(value => [...value].length <= limit).nullish();
const hex = z.string().regex(/^#[0-9a-f]{6}$/i);
const coordinate = z.number().int().min(0).max(320);
const size = coordinate.min(1);
const shape = z.discriminatedUnion("kind", [
  z.object({
    kind: z.literal("rect"), x: coordinate, y: coordinate, width: size, height: size,
    radius: coordinate.optional(), color: hex,
  }).strict(),
  z.object({ kind: z.literal("circle"), x: coordinate, y: coordinate, radius: size, color: hex }).strict(),
  z.object({
    kind: z.literal("line"), points: z.array(z.tuple([coordinate, coordinate])).min(2).max(16),
    width: size.max(18), color: hex,
  }).strict(),
  z.object({
    kind: z.literal("path"), d: z.string().min(1).max(900).regex(/^[Mm][MmLlHhVvCcSsQqTtAaZz0-9., +-]*$/), color: hex,
  }).strict(),
]);
const shapes = z.array(shape).min(1).max(28);
const image = z.object({
  url: z.string().regex(/^https:\/\/yleum\.ru\/minio\/omnia-images\/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\/[0-9a-f]{32}\.png(?![\s\S])/),
  kind: z.enum(["photo", "illustration", "cutout"]),
}).strict().nullish();
const artwork = z.object({ background: hex, shapes, image }).strict().nullish();
const actionArt = z.object({
  shapes, image,
  motion: z.object({
    rotate: z.number().int().min(-35).max(35),
    rise: z.number().int().min(-16).max(16),
    scale: z.number().min(.85).max(1.15),
    duration_ms: z.number().int().min(250).max(1800),
  }).strict().nullish(),
}).strict().nullish();
const formStep = z.object({
  title: requiredTitle, description, fields: z.number().int().min(1).max(16),
}).strict();
const integer = (min: number, max: number) => z.number().int().min(min).max(max).nullish();
const font = z.enum(["sans", "serif", "mono", "condensed", "rounded", "display"]).nullish();
const align = z.enum(["left", "center", "right"]).nullish();
const columns = z.union([z.literal(1), z.literal(2)]);
const corner = z.number().int().min(0).max(40);
const corners = z.tuple([corner, corner, corner, corner]).nullish();
const part = z.object({
  fill: hex.nullish(), ink: hex.nullish(), outline: hex.nullish(), stroke: integer(0, 5),
  edge: z.enum(["solid", "dashed", "dotted", "double"]).nullish(), corners, font, weight: integer(400, 1000),
}).strict().nullish();
const actionAlignment = z.enum(["left", "center", "right", "stretch"]).nullish();
const direction = z.object({
  catalog_action: actionAlignment,
  form: z.object({
    columns: columns.nullish(), action_align: actionAlignment,
    action_width: integer(40, 100), gap: integer(6, 28), padding: integer(0, 28),
    surface: z.enum(["plain", "panel", "outline", "tinted"]).nullish(),
    field_style: z.enum(["outline", "filled", "underline"]).nullish(),
  }).strict().nullish(),
  composition: z.enum(["atelier", "journal", "studio"]).nullish(),
  parts: z.object({
    header: part, navigation: part, selected: part,
    action: part, field: part, price: part, status: part,
  }).strict().nullish(),
  card_corners: corners, texture: z.enum(["dots", "grid", "stripes", "none"]).nullish(),
  rhythm: z.enum(["equal", "lead", "alternate"]).nullish(),
  paper: hex.nullish(), ink: hex.nullish(), surface: hex.nullish(), accent: hex.nullish(),
  outline: hex.nullish(), shadow_color: hex.nullish(), font, heading_font: font,
  heading_size: integer(22, 60), heading_weight: integer(400, 1000), tracking: integer(-5, 10),
  uppercase: z.boolean().nullish(), align, stroke: integer(0, 5), radius: integer(0, 40),
  button_radius: integer(0, 48), gap: integer(6, 28), padding: integer(8, 28),
  shadow_x: integer(-8, 8), shadow_y: integer(-8, 8), shadow_blur: integer(0, 32),
  columns: columns.nullish(), enter: z.enum(["rise", "slide", "fade", "none"]).nullish(),
  press: z.enum(["push", "lift", "tilt", "none"]).nullish(), duration_ms: integer(100, 900),
}).strict().nullish();
const components = z.array(z.object({
  slot: z.enum(["top", "body", "bottom"]), title: requiredTitle, eyebrow: title, caption: description,
  artwork, art_position: z.enum(["top", "left", "right", "bottom"]).optional(),
  background: hex.nullish(), ink: hex.nullish(), align, span: columns.optional(),
  radius: integer(0, 40), tilt: integer(-5, 5),
}).strict()).min(1).max(6).nullish();
const uniqueOrder = (entries: unknown[]) => new Set(entries).size === entries.length;
const fieldOrder = z.union([
  z.array(z.number().int().min(1).max(16)).min(1).max(16).refine(uniqueOrder),
  z.array(z.string().trim().min(1).max(120)).min(1).max(16)
    .refine(entries => uniqueOrder(entries.map(title => title.toLocaleLowerCase("ru-RU")))),
]).nullish();
const frontend = z.custom<Frontend>(isFrontend).nullish();
const screen = z.object({
  frontend, item_frontend: frontend,
  spec: z.unknown().transform(value => readLayout(value, "screen")).optional(),
  direction, components,
  nav_label: homeCopy(24),
  title,
  description,
  layout: z.enum(["list", "cards"]).nullable().optional(),
  artwork,
  form_steps: z.array(formStep).min(1).max(8).nullish(),
  screen_blocks: z.array(z.enum(["top", "intro", "body", "artwork", "module", "bottom"])).min(1).max(6).refine(uniqueOrder).nullish(),
  form_blocks: z.array(z.enum(["fields", "total", "actions"])).min(1).max(3).refine(uniqueOrder).nullish(),
  field_order: fieldOrder,
}).strict();
const role = z.object({
  frontend, navigation_frontend: frontend,
  navigation_position: z.enum(["top", "bottom", "floating"]).optional(),
  spec: z.unknown().transform(value => readLayout(value, "home")).optional(),
  direction, components,
  navigation: z.array(section).max(sections.length).default([]),
  home_title: homeCopy(60),
  home_description: homeCopy(500),
  home_layout: z.enum(["standard", "compact", "sections-first", "direct"]).default("standard"),
  visual_style: z.enum(["editorial", "gallery", "poster"]).nullish(),
  primary: section.nullable().optional(),
  primary_label: title,
  primary_art: actionArt,
  home_blocks: z.array(z.enum(["intro", "artwork", "cards", "sections", "action"])).max(5).refine(uniqueOrder).nullish(),
  home_artwork: artwork,
  home_cards: z.array(z.object({
    section, title: requiredTitle, description, tone: z.enum(["plain", "accent"]).optional(),
  }).strict()).max(4).nullish(),
  screens: z.record(z.string().refine(value => section.safeParse(value).success), screen).default({}),
}).strict();
const design = z.object({
  roles: z.object({ admin: role.optional(), staff: role.optional(), customer: role.optional() }).strict().default({}),
}).strict().superRefine(({ roles }, ctx) => {
  for (const [roleName, entry] of Object.entries(roles)) {
    if (entry?.home_layout === "direct" && (roleName !== "customer" || !entry.primary || entry.primary === "team")) {
      ctx.addIssue({ code: "custom", path: ["roles", roleName, "primary"],
        message: "Для прямого входа выберите доступный клиенту раздел" });
    }
    for (const [sectionName, layout] of Object.entries(entry?.screens ?? {})) {
      if (roleName === "customer" && (sectionName === "forms" || sectionName === "calculator")) continue;
      for (const key of ["form_blocks", "field_order"] as const) {
        if (layout[key] != null) ctx.addIssue({ code: "custom", path: ["roles", roleName, "screens", sectionName, key],
          message: "Порядок полей и блоков доступен в анкетах и калькуляторе для клиента" });
      }
    }
  }
});

export type ScreenDesign = z.infer<typeof screen>;
export type RoleDesign = z.infer<typeof role>;

export function readRoleDesign(source: unknown, actor: "admin" | "staff" | "customer"): RoleDesign {
  const parsed = design.safeParse(source);
  return (parsed.success && parsed.data.roles[actor]) || role.parse({});
}

export function arrangeNavigation(entries: Destination[], order: RoleDesign["navigation"]): Destination[] {
  const remaining = new Map(entries.slice(1).map(entry => [entry.id, entry]));
  const arranged = entries.slice(0, 1);
  for (const id of order) {
    const entry = remaining.get(id);
    if (entry) {
      arranged.push(entry);
      remaining.delete(id);
    }
  }
  return arranged.concat([...remaining.values()]);
}
