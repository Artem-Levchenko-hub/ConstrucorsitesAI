import { createHash } from "node:crypto";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { inProjectTransaction, orderWasCancelled } from "@/lib/modular/transaction";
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
  if (!item.success || (operation !== "add" && operation !== "remove" && operation !== "subtract")) return "unavailable";
  return inProjectTransaction(async client => {
    await lockCart(client, actor.id);
    const identity = [actor.id, item.data];
    if (operation !== "add") {
      if (operation === "subtract") {
        const reduced = await client.query(`
          update module_cart_items set quantity = quantity - 1
          where customer_id = $1 and item_id = $2 and quantity > 1
        `, identity);
        if (reduced.rowCount === 1) return "changed";
      }
      await client.query("delete from module_cart_items where customer_id = $1 and item_id = $2", identity);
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
    `, identity);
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

type OpenOrderStatus = "submitted" | "ready" | "collected";
type OrderStatus = OpenOrderStatus | "cancelled";
export type Order = { id: string; status: OrderStatus; total_minor: string; names: string[]; created_at: Date };
export type OrderFilter = "all" | "active" | "submitted" | "ready" | "closed";
export function readOrderFilter(value: unknown, fallback: OrderFilter): OrderFilter {
  return value === "all" || value === "active" || value === "submitted" || value === "ready" || value === "closed"
    ? value : fallback;
}

export async function listOrders(actor: ModuleActor, filter: OrderFilter): Promise<Order[]> {
  const queue = actor.role !== "customer" && ["active", "submitted", "ready"].includes(filter);
  return (await pool.query<Order>(`
    with visible as (
      select o.id, o.created_at, o.total_minor,
        case when c.order_id is null then o.status else 'cancelled' end as status
      from module_orders as o
      left join module_order_cancellations as c on c.order_id = o.id
      where ($2 <> 'customer' or o.customer_id = $1)
    )
    select id, created_at, total_minor, status, array(
      select concat(line.name, ' × ', line.quantity) from module_order_items as line
      where line.order_id = visible.id order by line.name, line.item_id
    ) as names
    from visible
    where ($3 = 'all'
      or ($3 = 'active' and status in ('submitted', 'ready'))
      or ($3 = 'closed' and status in ('collected', 'cancelled'))
      or status = $3)
    order by case when $4::boolean then created_at end asc,
             case when not $4 then created_at end desc, id
    limit 50
  `, [actor.id, actor.role, filter, queue])).rows;
}

export async function changeOrder(actor: ModuleActor, form: FormData) {
  const id = z.string().uuid().safeParse(form.get("order"));
  const action = form.get("intent");
  const expected = form.get("status");
  if (!id.success || (action !== "advance" && action !== "cancel")
    || (expected !== "submitted" && expected !== "ready")
    || (actor.role === "customer" && (action !== "cancel" || expected !== "submitted"))) return "unavailable";
  return inProjectTransaction(async client => {
    const locked = await client.query<{ status: OpenOrderStatus; total_minor: string }>(`
      select status, total_minor::text from module_orders
      where id = $1 and ($2 <> 'customer' or customer_id = $3) for update
    `, [id.data, actor.role, actor.id]);
    const order = locked.rows[0];
    if (!order) return "unavailable";
    if (await orderWasCancelled(client, id.data)) return action === "cancel" ? "cancelled" : "unavailable";
    if (order.status !== expected) return "unavailable";
    const hasPayments = composition.install_order.includes("payments");
    const paid = hasPayments && (action === "cancel" || expected === "ready")
      && (await client.query("select 1 from module_payments where kind = 'order' and subject_id = $1", [id.data])).rowCount === 1;
    if (action === "advance") {
      if (expected === "ready" && hasPayments && Number(order.total_minor) > 0 && !paid) return "payment-required";
      await client.query("update module_orders set status = $1 where id = $2", [expected === "submitted" ? "ready" : "collected", id.data]);
      return "updated";
    }

    if (paid) return "payment-recorded";
    if (composition.composition.integrations.some(item => item === "yookassa")) {
      const active = await client.query(`
        select 1 from module_online_payments where kind = 'order' and subject_id = $1 and state <> 'canceled'
      `, [id.data]);
      if (active.rowCount) return "online-pending";
    }
    return cancelAndRestock(client, id.data, actor.id);
  });
}

async function cancelAndRestock(client: PoolClient, orderId: string, actorId: string) {
  // Checkout locks catalog items in this same order. Check the stock cap while
  // holding those locks so cancellation and stock return succeed together.
  const lines = await client.query<{ in_stock: number; quantity: number }>(`
    select item.in_stock, line.quantity from module_order_items as line
    join module_catalog_items as item on item.id = line.item_id
    where line.order_id = $1 order by item.id for update of item
  `, [orderId]);
  if (lines.rows.some(line => line.in_stock + line.quantity > 1_000_000)) return "stock-limit";
  await client.query(`
    insert into module_order_cancellations (order_id, cancelled_by) values ($1, $2)
  `, [orderId, actorId]);
  await client.query(`
    update module_catalog_items as item set in_stock = item.in_stock + line.quantity, revision = item.revision + 1
    from module_order_items as line where line.order_id = $1 and line.item_id = item.id
  `, [orderId]);
  return "cancelled";
}
