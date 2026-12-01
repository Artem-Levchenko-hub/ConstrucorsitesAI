import { createHash } from "node:crypto";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { inProjectTransaction } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";

type CartLine = { id: string; name: string; price_minor: number; in_stock: number; visible: boolean; quantity: number };
type Cart = { lines: CartLine[]; amount: number; quote: string; available: boolean };

const cartSql = `
  select item.id, item.name, item.price_minor, item.in_stock, item.visible, cart.quantity
  from module_cart_items as cart join module_catalog_items as item on item.id = cart.item_id
  where cart.customer_id = $1 order by item.id
`;

function quoteCart(lines: CartLine[]): Cart {
  const quote = createHash("sha256")
    .update(JSON.stringify(lines.map(line => [line.id, line.name, line.quantity, line.price_minor])))
    .digest("hex");
  const amount = lines.reduce((sum, line) => sum + line.quantity * line.price_minor, 0);
  return { lines, amount, quote, available: lines.length > 0 && lines.every(line => line.visible && line.in_stock >= line.quantity) };
}

export async function loadCart(actor: ModuleActor): Promise<Cart> {
  if (actor.role !== "customer") return quoteCart([]);
  return quoteCart((await pool.query<CartLine>(cartSql, [actor.id])).rows);
}

async function lockCart(client: PoolClient, customerId: string) {
  await client.query("select pg_advisory_xact_lock(hashtextextended('module-cart:' || $1, 0))", [customerId]);
}

export async function changeCart(actor: ModuleActor, form: FormData) {
  if (actor.role !== "customer") return "unavailable";
  const item = z.string().uuid().safeParse(form.get("item"));
  const operation = form.get("quantity");
  if (!item.success || (operation !== "add" && operation !== "remove")) return "unavailable";
  return inProjectTransaction(async client => {
    await lockCart(client, actor.id);
    if (operation === "remove") {
      await client.query("delete from module_cart_items where customer_id = $1 and item_id = $2", [actor.id, item.data]);
      return "changed";
    }
    const result = await client.query(`
      insert into module_cart_items as cart (customer_id, item_id, quantity)
      select $1, item.id, 1 from module_catalog_items as item
      where item.id = $2 and item.visible and item.in_stock >= 1
        and (exists (select 1 from module_cart_items where customer_id = $1 and item_id = item.id)
          or (select count(*) from module_cart_items where customer_id = $1) < 50)
      on conflict (customer_id, item_id) do update set quantity = cart.quantity + 1
        where cart.quantity < least(99, (select in_stock from module_catalog_items where id = $2))
    `, [actor.id, item.data]);
    return result.rowCount === 1 ? "changed" : "unavailable";
  });
}

export async function checkout(actor: ModuleActor, form: FormData) {
  if (actor.role !== "customer") return "unavailable";
  const request = z.string().uuid().safeParse(form.get("request"));
  const quote = form.get("quote");
  if (!request.success || typeof quote !== "string") return "unavailable";
  return inProjectTransaction(async client => {
    await lockCart(client, actor.id);
    const existing = await client.query("select id from module_orders where customer_id = $1 and checkout_id = $2", [actor.id, request.data]);
    if (existing.rowCount) return "placed";

    const cart = quoteCart((await client.query<CartLine>(cartSql + " for update of item", [actor.id])).rows);
    if (!cart.available || cart.quote !== quote) return "quote-changed";
    const order = await client.query<{ id: string }>(`
      insert into module_orders (customer_id, checkout_id, total_minor) values ($1, $2, $3) returning id
    `, [actor.id, request.data, cart.amount]);
    await client.query(`
      insert into module_order_items (order_id, item_id, name, quantity, price_minor)
      select $1, item.id, item.name, cart.quantity, item.price_minor
      from module_cart_items as cart join module_catalog_items as item on item.id = cart.item_id
      where cart.customer_id = $2
    `, [order.rows[0].id, actor.id]);
    await client.query(`
      update module_catalog_items as item set in_stock = item.in_stock - cart.quantity, revision = item.revision + 1
      from module_cart_items as cart where cart.customer_id = $1 and item.id = cart.item_id
    `, [actor.id]);
    await client.query("delete from module_cart_items where customer_id = $1", [actor.id]);
    return "placed";
  });
}

export type Order = { id: string; status: "submitted" | "ready" | "collected"; total_minor: string; names: string[] };

export async function listOrders(actor: ModuleActor, history: boolean): Promise<Order[]> {
  const result = await pool.query<Order>(`
    select id, status, total_minor, array(
      select concat(line.name, ' × ', line.quantity) from module_order_items as line
      where line.order_id = customer_order.id order by line.name, line.item_id
    ) as names
    from module_orders as customer_order
    where ($2 <> 'customer' or customer_id = $1) and ($3::boolean or status <> 'collected')
    order by created_at desc, id limit 50
  `, [actor.id, actor.role, history]);
  return result.rows;
}

export async function advanceOrder(actor: ModuleActor, form: FormData) {
  if (actor.role === "customer") return "unavailable";
  const id = z.string().uuid().safeParse(form.get("order"));
  const expected = form.get("status");
  if (!id.success || (expected !== "submitted" && expected !== "ready")) return "unavailable";
  const paymentRequired = expected === "ready" && composition.install_order.includes("payments");
  const paymentCondition = paymentRequired ? `and (total_minor = 0 or exists (
    select 1 from module_payments where kind = 'order' and subject_id = module_orders.id
  ))` : "";
  const result = await pool.query(`update module_orders set status = $1 where id = $2 and status = $3 ${paymentCondition}`, [
    expected === "submitted" ? "ready" : "collected", id.data, expected,
  ]);
  return result.rowCount === 1 ? "updated" : paymentRequired ? "payment-required" : "unavailable";
}
