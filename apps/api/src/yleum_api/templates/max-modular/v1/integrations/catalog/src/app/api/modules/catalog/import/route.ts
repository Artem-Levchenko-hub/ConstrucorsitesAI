import { z } from "zod";
import { pool } from "@/lib/db";
import { resolveModuleActor } from "@/lib/modular/actor";
import composition from "@/lib/modular/composition.json";

const input = z.object({
  actor: z.string().regex(/^[1-9][0-9]{0,18}$/),
  provider: z.enum(["moysklad", "iiko"]),
  items: z.array(z.object({
    id: z.string().min(1).max(120), name: z.string().trim().min(1).max(120),
    description: z.string().max(1200), currency: z.literal("RUB"),
    price: z.number().finite().min(0).max(10_000_000).nullable(),
    available_quantity: z.number().finite().nullable().optional(),
  })).max(150),
});

export async function POST(request: Request) {
  const contentType = request.headers.get("content-type")?.split(";", 1)[0].trim();
  const origin = process.env.OMNIA_PUBLIC_APP_ORIGIN || new URL(request.url).origin;
  if (request.headers.get("origin") !== origin.replace(/\/$/, "") || contentType !== "application/json") {
    return new Response(null, { status: 403 });
  }
  if (Number(request.headers.get("content-length")) > 240_000) {
    return new Response(null, { status: 413 });
  }
  const actor = await resolveModuleActor();
  if (actor?.role !== "admin" || actor.id === "preview") return new Response(null, { status: 403 });
  const raw = await request.text();
  if (raw.length > 240_000) return new Response(null, { status: 413 });
  let data: unknown;
  try { data = JSON.parse(raw); } catch { return new Response(null, { status: 422 }); }
  const parsed = input.safeParse(data);
  if (!parsed.success || !composition.composition.integrations.includes(parsed.data.provider)) return new Response(null, { status: 422 });
  if (actor.id !== parsed.data.actor) return new Response(null, { status: 409 });
  const rows = parsed.data.items.flatMap(item => item.price === null ? [] : [{
    id: item.id, name: item.name, description: item.description, price: Math.round(item.price * 100),
    stock: Math.max(0, Math.min(1_000_000, Math.floor(item.available_quantity ?? 0))),
  }]);
  const result = await pool.query(`insert into module_catalog_items (
      name, description, price_minor, in_stock, visible, external_provider, external_id
    ) select name, description, price, stock, false, $1, id
      from jsonb_to_recordset($2::jsonb) as product(id text, name text, description text, price int, stock int)
    on conflict (external_provider, external_id) do nothing`, [parsed.data.provider, JSON.stringify(rows)]);
  return Response.json({ imported: result.rowCount ?? 0, skipped: parsed.data.items.length - (result.rowCount ?? 0) });
}
