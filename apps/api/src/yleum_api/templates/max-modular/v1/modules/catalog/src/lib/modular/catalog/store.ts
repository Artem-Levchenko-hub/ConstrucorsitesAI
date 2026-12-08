import { kindSql, serviceSql } from "./kind";
import { z } from "zod";
import type { ModuleActor } from "@/lib/modular/actor";
import { pool } from "@/lib/db";
import { inProjectTransaction } from "@/lib/modular/transaction";
import { money } from "@/lib/modular/money";

export async function catalogTotals() {
  const { rows } = await pool.query<{ available: string; sold_out: string; services: string; hidden: string }>(`
    select count(*) filter (where visible and not service and in_stock > 0) as available,
           count(*) filter (where visible and not service and in_stock = 0) as sold_out,
           count(*) filter (where visible and service) as services,
           count(*) filter (where not visible) as hidden
    from (select visible, in_stock, ${serviceSql} as service from module_catalog_items item) classified
  `);
  return rows[0];
}

export type CatalogItem = {
  kind: "product" | "service" | null;
  service: boolean;
  id: string;
  name: string;
  description: string;
  category: string;
  photo: string;
  price_minor: number;
  in_stock: number;
  visible: boolean;
  revision: number;
};

const catalog = `module_catalog_items item left join module_catalog_details on item_id = id`;
const columns = `${kindSql} as kind, ${serviceSql} as service, id, name, description, price_minor, in_stock, visible, revision,
  coalesce(category, '') as category, coalesce(photo, '') as photo`;
const catalogId = z.string().uuid();
const stock = z.string().regex(/^\d{1,7}$/).transform(Number).pipe(z.number().max(1_000_000));

const itemFields = z.object({
  kind: z.enum(["auto", "product", "service"]),
  name: z.string().trim().min(1).max(120),
  description: z.string().trim().max(1200),
  category: z.string().trim().max(48),
  photo: z.string().trim().max(2048).refine(value => {
    if (!value) return true;
    try {
      const url = new URL(value);
      return value.startsWith("https://") && !url.username && !url.password;
    } catch { return false; }
  }),
  price: money,
  stock,
  visible: z.boolean(),
});

const itemIdentity = z.object({
  id: catalogId,
  revision: z.string().regex(/^\d{1,10}$/).transform(Number).pipe(z.number().min(1).max(2_147_483_646)),
});

export const catalogPageSize = 30;
const russianUppercase = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ";
const russianLowercase = russianUppercase.toLowerCase();

export async function listCatalog(includeHidden: boolean, after: string, search: string, visibility: "all" | "visible" | "hidden", category = ""): Promise<CatalogItem[]> {
  const cursor = catalogId.safeParse(after);
  const result = await pool.query<CatalogItem>(`
    select ${columns} from ${catalog}
    where ($1::boolean or visible) and ($2::uuid is null or id > $2::uuid)
      and ($3 = '' or strpos(lower(translate(name || ' ' || description, $5, $6)), $3) > 0)
      and ($4 = 'all' or visible = ($4 = 'visible'))
      and ($7 = '' or category = $7)
    order by id limit ${catalogPageSize + 1}
  `, [
    includeHidden, cursor.success ? cursor.data : null, search.toLowerCase(), includeHidden ? visibility : "all",
    russianUppercase, russianLowercase, category,
  ]);
  return result.rows;
}

export async function listCategories(includeHidden: boolean) {
  const result = await pool.query<{ category: string }>(`
    select distinct category from ${catalog}
    where ($1::boolean or visible) and category <> '' order by category
  `, [includeHidden]);
  return result.rows.map(row => row.category);
}

export async function getVisibleCatalogItem(id: string): Promise<CatalogItem | null> {
  const key = catalogId.safeParse(id);
  if (!key.success) return null;
  const result = await pool.query<CatalogItem>(`
    select ${columns} from ${catalog} where id = $1::uuid and visible
  `, [key.data]);
  return result.rows[0] ?? null;
}

export async function saveCatalogItem(form: FormData): Promise<"saved" | "invalid" | "conflict"> {
  const fields = itemFields.safeParse({
    kind: form.get("kind") ?? "auto", name: form.get("name"), description: form.get("description"),
    category: form.get("category") ?? "", photo: form.get("photo") ?? "",
    price: form.get("price"), stock: form.get("stock"), visible: form.get("visible") === "on",
  });
  if (!fields.success) return "invalid";
  const { name, description, price, stock: quantity, visible } = fields.data;
  const values = [name, description, price, quantity, visible];
  const identity = itemIdentity.safeParse({ id: form.get("id"), revision: form.get("revision") });
  if (form.has("id") && !identity.success) return "invalid";
  return inProjectTransaction(async client => {
    const result = identity.success ? await client.query<{ id: string }>(`
      update module_catalog_items set name = $1, description = $2, price_minor = $3,
        in_stock = $4, visible = $5, revision = revision + 1
      where id = $6 and revision = $7 returning id
    `, [...values, identity.data.id, identity.data.revision]) : await client.query<{ id: string }>(`
      insert into module_catalog_items (name, description, price_minor, in_stock, visible)
      values ($1, $2, $3, $4, $5) returning id
    `, values);
    if (!result.rows.length) return "conflict";
    if (form.has("kind")) {
      const id = result.rows[0].id;
      if (fields.data.kind === "auto") await client.query("delete from module_catalog_kind where item_id = $1", [id]);
      else await client.query(`
        insert into module_catalog_kind (item_id, kind) values ($1, $2)
        on conflict (item_id) do update set kind = excluded.kind
      `, [id, fields.data.kind]);
    }
    if (form.has("photo") || form.has("category")) {
      await client.query(`
        insert into module_catalog_details (item_id, category, photo) values ($1, $2, $3)
        on conflict (item_id) do update set category = excluded.category, photo = excluded.photo
      `, [result.rows[0].id, fields.data.category, fields.data.photo]);
    }
    return "saved";
  });
}

export async function catalogCounts() {
  return (await pool.query<{ visible: number; hidden: number; available: number }>(`
    select count(*) filter (where visible)::int as visible,
      count(*) filter (where not visible)::int as hidden,
      count(*) filter (where visible and in_stock > 0)::int as available
    from module_catalog_items
  `)).rows[0];
}

type StockMember = { id: string; membership: string; allowed: boolean };

export async function stockMembers(actor: ModuleActor): Promise<StockMember[]> {
  if (actor.role !== "admin") return [];
  return (await pool.query<StockMember>(`
    select t.max_user_id as id, t.granted_at::text as membership, a.max_user_id is not null as allowed
    from module_team t left join module_stock_access a using (max_user_id)
    where t.role = 'staff' order by t.max_user_id
  `)).rows;
}

export async function changeStockAccess(actor: ModuleActor, form: FormData) {
  const id = form.get("member");
  const membership = form.get("membership");
  const intent = form.get("access");
  if (actor.role !== "admin" || typeof id !== "string" || typeof membership !== "string"
    || (intent !== "allow" && intent !== "revoke")) return "access-denied";
  return inProjectTransaction(async client => {
    if (actor.id !== "preview") {
      const admin = await client.query(
        "select 1 from module_team where max_user_id = $1 and role = 'admin' for share", [actor.id],
      );
      if (!admin.rowCount) return "access-denied";
    }
    // Lock the same membership as the stock writer. A removal also deletes its grant.
    const member = await client.query(`
      select 1 from module_team where max_user_id = $1 and role = 'staff'
        and granted_at::text = $2 for update
    `, [id, membership]);
    if (!member.rowCount) return "access-denied";
    await client.query(intent === "allow"
      ? "insert into module_stock_access (max_user_id) values ($1) on conflict do nothing"
      : "delete from module_stock_access where max_user_id = $1", [id]);
    return "access-saved";
  });
}

const accessQuery = "select 1 from module_stock_access where max_user_id = $1";

export async function canEditStock(actor: ModuleActor) {
  return actor.role === "staff" && (await pool.query(accessQuery, [actor.id])).rowCount === 1;
}

export async function changeStock(actor: ModuleActor, form: FormData) {
  if (actor.role !== "staff") return "access-denied";
  const item = itemIdentity.extend({ stock }).safeParse({
    id: form.get("id"), revision: form.get("revision"), stock: form.get("stock"),
  });
  if (!item.success) return "invalid-stock";
  return inProjectTransaction(async client => {
    const member = await client.query(
      "select 1 from module_team where max_user_id = $1 and role = 'staff' for share", [actor.id],
    );
    if (!member.rowCount || !(await client.query(accessQuery, [actor.id])).rowCount) return "access-denied";
    const changed = await client.query(`
      update module_catalog_items item set in_stock = $1, revision = revision + 1
      where id = $2 and revision = $3 and not (${serviceSql})
    `, [item.data.stock, item.data.id, item.data.revision]);
    return changed.rowCount === 1 ? "stock-saved" : "conflict";
  });
}
