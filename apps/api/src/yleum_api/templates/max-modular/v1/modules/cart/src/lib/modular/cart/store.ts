import { newBusinessAction } from "@/lib/modular/business-trial";
import { reservePickup } from "./pickup";
import { fulfillmentFields, fulfillmentJoin, type Fulfillment } from "./fulfillment";
import { sellingSql } from "../catalog/kind";
import { createHash, randomUUID } from "node:crypto";
import type { PoolClient } from "pg";
import { z } from "zod";
import { pool } from "@/lib/db";
import type { ModuleActor } from "@/lib/modular/actor";
import { inProjectTransaction } from "@/lib/modular/transaction";
import composition from "@/lib/modular/composition.json";

type CartLine = { id: string; name: string; price_minor: number; in_stock: number; visible: boolean; quantity: number };
type Cart = { lines: CartLine[]; amount: number; quote: string; available: boolean };

const cartSql = `
  select item.id, item.name, item.price_minor, item.in_stock, (${sellingSql}) as visible, cart.quantity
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

// A repeat only fills an empty cart. A second tap cannot double quantities,
// replace a newer selection, charge a card or create another order.
export async function repeatOrder(actor: ModuleActor, order: unknown) {
  const id = z.string().uuid().safeParse(order);
  if (actor.role !== "customer" || !id.success) return "repeat-unavailable";
  return inProjectTransaction(async client => {
    await lockCart(client, actor.id);
    if ((await client.query("select 1 from module_cart_items where customer_id = $1 limit 1", [actor.id])).rowCount) {
      return "cart-not-empty";
    }
    const result = await client.query<{ changed: boolean; available: boolean }>(`
      select (item.price_minor <> line.price_minor or item.name <> line.name) as changed,
             (${sellingSql} and item.in_stock >= line.quantity) as available
      from module_orders o join module_order_items line on line.order_id = o.id
      join module_catalog_items item on item.id = line.item_id
      where o.customer_id = $1 and o.id = $2 and o.status = 'collected'
      order by item.id for share of item
    `, [actor.id, id.data]);
    if (!result.rows.length || result.rows.length > 50 || result.rows.some(row => !row.available)) return "repeat-unavailable";
    await client.query(`
      insert into module_cart_items (customer_id, item_id, quantity)
      select $1, item_id, quantity from module_order_items where order_id = $2
    `, [actor.id, id.data]);
    return result.rows.some(row => row.changed) ? "repeat-changed" : "repeated";
  });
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
      where item.id = $2 and ${sellingSql} and item.in_stock >= 1
        and (exists (select 1 from module_cart_items where customer_id = $1 and item_id = item.id)
          or (select count(*) from module_cart_items where customer_id = $1) < 50)
      on conflict (customer_id, item_id) do update set quantity = cart.quantity + 1
        where cart.quantity < least(99, (select in_stock from module_catalog_items where id = $2))
    `, identity);
    return result.rowCount === 1 ? "changed" : "unavailable";
  });
}

export async function checkout(actor: ModuleActor, form: FormData) {
  const result = await placeOrder(actor, form);
  return typeof result === "string" ? result : "placed";
}

export async function placeOrder(actor: ModuleActor, form: FormData): Promise<"unavailable" | "quote-changed" | "slot-gone" | { id: string }> {
  if (actor.role !== "customer") return "unavailable";
  const request = z.string().uuid().safeParse(form.get("request"));
  const pickup = z.object({ time: z.string().trim().max(64), note: z.string().trim().max(300) })
    .safeParse({ time: form.get("time") ?? "", note: form.get("note") ?? "" });
  if (!pickup.success) return "unavailable";
  const quote = form.get("quote");
  if (!request.success || typeof quote !== "string") return "unavailable";
  return inProjectTransaction(async client => {
    await lockCart(client, actor.id);
    const existing = await client.query<{ id: string }>("select id from module_orders where customer_id = $1 and checkout_id = $2", [actor.id, request.data]);
    if (existing.rowCount) return existing.rows[0];

    const window = await reservePickup(client,form.get("window"));
    if (!window) return "slot-gone";
    // Lock first, then read the current catalog in a new READ COMMITTED
    // statement. A concurrent pause can live in another table.
    await client.query(`
      select item.id from module_catalog_items item
      join module_cart_items cart on cart.item_id=item.id
      where cart.customer_id=$1 order by item.id for update of item
    `,[actor.id]);
    const cart = quoteCart((await client.query<CartLine>(cartSql, [actor.id])).rows);
    if (!cart.available || cart.quote !== quote) return "quote-changed";
    const order=await createOrder(client,actor.id,request.data,cart,window,pickup.data);
    await client.query("delete from module_cart_items where customer_id = $1", [actor.id]);
    return order;
  });
}

// Orders approved from a request bypass the shopping cart, preserving all
// existing cart contents. The same stock, pickup and snapshot writes apply.
async function createOrder(client:PoolClient,customer:string,key:string,cart:Cart,
  window:NonNullable<Awaited<ReturnType<typeof reservePickup>>>,pickup:{time:string;note:string}, receipt = key) {
  const {id}=(await client.query<{id:string}>(`
    insert into module_orders(customer_id,checkout_id,total_minor) values($1,$2,$3) returning id
  `,[customer,key,cart.amount])).rows[0];
  await client.query(`insert into module_order_fulfillment(order_id,window_id,due_at)
    values ($1,$2,coalesce((select starts_at from module_pickup_windows where id=$2),
      case when $3::int>0 then now()+make_interval(mins=>$3) end))`,[id,window.id,window.lead]);
  if ((!window.id && pickup.time) || pickup.note) {
    await client.query("insert into module_pickup_notes(order_id,preferred_time,note) values($1,$2,$3)",
      [id,window.id ? "" : pickup.time,pickup.note]);
  }
  const lines=JSON.stringify(cart.lines);
  await client.query(`insert into module_order_items(order_id,item_id,name,quantity,price_minor)
    select $1,id,name,quantity,price_minor from jsonb_to_recordset($2::jsonb)
    as line(id uuid,name text,quantity int,price_minor int)`,[id,lines]);
  await client.query(`update module_catalog_items item set in_stock=item.in_stock-line.quantity,revision=item.revision+1
    from jsonb_to_recordset($1::jsonb) as line(id uuid,quantity int) where item.id=line.id`,[lines]);
  newBusinessAction(client, customer, "cart", receipt);
  return {id};
}

export async function orderFromRequest(client:PoolClient,actor:ModuleActor,request:string,
  item:{id:string;name:string;price:number;quantity:number},selected:unknown) {
  if(actor.role!=="customer" || !Number.isInteger(item.quantity) || item.quantity<1 || item.quantity>99) return null;
  const window=await reservePickup(client,selected);
  if(!window) return null;
  await client.query("select id from module_catalog_items where id=$1 for update",[item.id]);
  const rows=await client.query<CartLine>(`
    select id,name,price_minor,in_stock,(${sellingSql}) as visible,$2::int as quantity
    from module_catalog_items item where id=$1 and name=$3 and price_minor=$4`,[item.id,item.quantity,item.name,item.price]);
  const cart=quoteCart(rows.rows);
  if(!cart.available) return null;
  return createOrder(client,actor.id,randomUUID(),cart,window,{time:"",note:"По заявке № "+request.slice(0,8)}, "form:"+request);
}

type OpenOrderStatus = "submitted" | "ready" | "collected";
type OrderStatus = OpenOrderStatus | "cancelled";
export type Order = Fulfillment & { id: string; status: OrderStatus; total_minor: string; names: string[]; paid: boolean; preferred_time: string | null; note: string | null; created_at: Date };
const orderFilters = z.enum(["all", "active", "submitted", "ready", "closed", "collected", "cancelled", "mine", "overdue"]);
export type OrderFilter = z.infer<typeof orderFilters>;
export function readOrderFilter(value: unknown, fallback: OrderFilter): OrderFilter {
  return orderFilters.safeParse(value).data ?? fallback;
}

export const orderPageSize = 25;

export async function listOrders(actor: ModuleActor, filter: OrderFilter, subject?: string,
  browse?: { offset: number; number: string }): Promise<Order[]> {
  if (browse && (!Number.isSafeInteger(browse.offset) || browse.offset < 0 ||
    (browse.number && !/^[0-9a-f]{4,8}$/.test(browse.number)))) return [];
  if (subject !== undefined && !z.string().uuid().safeParse(subject).success) return [];
  const paid = composition.install_order.includes("payments")
    ? "exists (select 1 from module_payments p where p.kind = 'order' and p.subject_id = visible.id)"
    : "false";
  const queue = actor.role !== "customer" && ["active", "submitted", "ready", "mine", "overdue"].includes(filter);
  return (await pool.query<Order>(`
    with visible as (
      select o.id, o.created_at, o.total_minor,
        case when c.order_id is null then o.status else 'cancelled' end as status
      from module_orders as o
      left join module_order_cancellations as c on c.order_id = o.id
      where ($2 <> 'customer' or o.customer_id = $1) and ($5::uuid is null or o.id = $5)
        and ($6::text is null or left(o.id::text, 8) like $6 || '%')
    )
    select visible.id, visible.created_at, total_minor, status, preferred_time, note, ${fulfillmentFields}, ${paid} as paid, array(
      select concat(line.name, ' × ', line.quantity) from module_order_items as line
      where line.order_id = visible.id order by line.name, line.item_id
    ) as names
    from visible left join module_pickup_notes on order_id = visible.id
    ${fulfillmentJoin}
    where ($3 = 'all'
      or ($3 = 'active' and status in ('submitted', 'ready'))
      or ($3 = 'closed' and status in ('collected', 'cancelled'))
      or ($3 = 'mine' and $2 <> 'customer' and status in ('submitted','ready') and f.assignee=$1
        and (t.max_user_id is not null or f.assignee='preview'))
      or ($3 = 'overdue' and status='submitted' and f.due_at < now())
      or status = $3)
    order by case when $4::boolean then f.due_at end asc nulls last,
             case when $4 then visible.created_at end asc,
             case when not $4 then visible.created_at end desc, visible.id
    limit $7 offset $8
  `, [actor.id, actor.role, filter, queue, subject ?? null, browse?.number || null,
    browse ? orderPageSize + 1 : 50, browse?.offset ?? 0])).rows;
}

export { changeOrder } from "./fulfillment";
