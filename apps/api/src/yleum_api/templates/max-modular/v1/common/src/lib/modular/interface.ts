import { z } from "zod";
import { moduleSectionIds, type Destination } from "./navigation";

const sections = ["team", ...moduleSectionIds] as const;
const section = z.enum(sections);
const requiredTitle = z.string().trim().min(1).max(60);
const title = requiredTitle.nullish();
const description = z.string().trim().min(1).max(160).nullable().optional();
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
const artwork = z.object({ background: hex, shapes }).strict().nullish();
const actionArt = z.object({
  shapes,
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
const screen = z.object({
  title,
  description,
  layout: z.enum(["list", "cards"]).nullable().optional(),
  artwork,
  form_steps: z.array(formStep).min(1).max(8).nullish(),
}).strict();
const role = z.object({
  navigation: z.array(section).max(sections.length).default([]),
  home_title: title,
  home_description: description,
  home_layout: z.enum(["standard", "compact", "sections-first"]).default("standard"),
  visual_style: z.enum(["editorial", "gallery", "poster"]).nullish(),
  primary: section.nullable().optional(),
  primary_label: title,
  primary_art: actionArt,
  home_blocks: z.array(z.enum(["intro", "artwork", "cards", "sections"])).max(4).nullish(),
  home_artwork: artwork,
  home_cards: z.array(z.object({
    section, title: requiredTitle, description, tone: z.enum(["plain", "accent"]).optional(),
  }).strict()).max(4).nullish(),
  screens: z.record(z.string().refine(value => section.safeParse(value).success), screen).default({}),
}).strict();
const design = z.object({
  roles: z.object({ admin: role.optional(), staff: role.optional(), customer: role.optional() }).strict().default({}),
}).strict();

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
