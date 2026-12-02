import { z } from "zod";
import type { Destination } from "./navigation";

const section = z.enum(["catalog", "cart", "orders", "booking", "payments", "analytics", "assistant", "team"]);
const title = z.string().trim().min(1).max(60).nullable().optional();
const description = z.string().trim().min(1).max(160).nullable().optional();
const screen = z.object({
  title,
  description,
  layout: z.enum(["list", "cards"]).nullable().optional(),
}).strict();
const role = z.object({
  navigation: z.array(section).max(8).default([]),
  home_title: title,
  home_description: description,
  home_layout: z.enum(["standard", "compact", "sections-first"]).default("standard"),
  primary: section.nullable().optional(),
  primary_label: title,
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
