import { lockAdmin, logTeam } from "@/lib/modular/access";
import { money } from "@/lib/modular/money";
import { kindSql, serviceSql, pausedSql, sellingSql } from "./kind";
import { z } from "zod";
import type { ModuleActor } from "@/lib/modular/actor";
import { pool } from "@/lib/db";
import { inProjectTransaction } from "@/lib/modular/transaction";
import { itemFields, stock, readSheet } from "./sheet";

export async function catalogTotals() {
  const { rows } = await pool.query<{ available: string; sold_out: string; services: string; hidden: string }>(`
    select count(*) filter (where visible and not service and not paused and in_stock > 0) as available,
           count(*) filter (where visible and not service and (paused or in_stock = 0)) as sold_out,
           count(*) filter (where visible and service) as services,
           count(*) filter (where not visible) as hidden
    from (select visible, in_stock, ${serviceSql} as service, ${pausedSql} as paused from module_catalog_items item) classified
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
  family: string;
  focus_x: number;
  focus_y: number;
  zoom: number;
  paused_until: Date | null;
  variant_count?: number;
  cursor_id?: string;
  has_extras: boolean;
  price_minor: number;
  in_stock: number;
  visible: boolean;
  revision: number;
};

const catalog = `module_catalog_items item
  left join module_catalog_details details on details.item_id = item.id
  left join module_catalog_display display on display.item_id = item.id`;
const columns = `${kindSql} as kind, ${serviceSql} as service, item.id, name, description, price_minor, in_stock, visible, revision,
  coalesce(category, '') as category, coalesce(photo, '') as photo,
  coalesce(family, '') as family, coalesce(focus_x, 50) as focus_x, coalesce(focus_y, 50) as focus_y,
  coalesce(zoom, 100) as zoom,
  exists(select 1 from module_catalog_extras x join (select item.id from module_catalog_items item where (${sellingSql}) and item.in_stock > 0) available on available.id=x.extra_id
         where x.item_id=item.id) as has_extras, case when paused_until > now() then paused_until end as paused_until`;
const catalogId = z.string().uuid();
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
    with matching as (
      select ${columns} from ${catalog}
      where ($1::boolean or visible)
        and ($3 = '' or strpos(lower(translate(name || ' ' || description || ' ' || coalesce(family,''), $5, $6)), $3) > 0)
        and ($4 = 'all' or visible = ($4 = 'visible'))
        and ($7 = '' or category = $7)
    ), choices as (
      select *, case when $1 or service or family = '' then 'item:' || id else 'family:' || family end as family_key
      from matching
    ), ranked as (
      select *, count(*) over (partition by family_key)::int as variant_count,
        first_value(id) over (partition by family_key order by id) as cursor_id,
        row_number() over (partition by family_key order by
          (paused_until is null and in_stock > 0) desc, price_minor, id) as rank
      from choices
    )
    select * from ranked where rank = 1 and ($2::uuid is null or cursor_id > $2::uuid)
    order by cursor_id limit ${catalogPageSize + 1}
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

// A hidden variant can link to its visible alternatives from an old basket.
// Never return the hidden row, price, description or picture to the browser.
export async function visibleVariants(id: string) {
  if (!catalogId.safeParse(id).success) return [];
  return (await pool.query<CatalogItem>(`
    select ${columns} from ${catalog}
    where item.visible and not (${serviceSql}) and display.family <> ''
      and display.family = (select family from module_catalog_display where item_id = $1)
    order by (item.in_stock > 0 and not (${pausedSql})) desc, price_minor, name, item.id
  `, [id])).rows;
}

export async function visibleExtras(id: string) {
  return (await pool.query<CatalogItem>(`
    select ${columns} from ${catalog}
    where (${sellingSql}) and item.in_stock > 0 and item.id in (
      select extra_id from module_catalog_extras where item_id = $1
    ) order by name, item.id
  `, [id])).rows;
}

const position = z.string().regex(/^\d{1,3}$/).transform(Number).pipe(z.number().max(100));
const framing = z.object({
  family: z.string().trim().max(120),
  x: position, y: position,
  zoom: z.string().regex(/^\d{3}$/).transform(Number).pipe(z.number().min(100).max(250)),
});

export async function saveCatalogItem(actor: ModuleActor, form: FormData): Promise<"saved" | "invalid" | "conflict" | "access-denied"> {
  const fields = itemFields.safeParse({
    kind: form.get("kind") ?? "auto", name: form.get("name"), description: form.get("description"),
    category: form.get("category") ?? "", photo: form.get("photo") ?? "",
    price: form.get("price"), stock: form.get("stock"), visible: form.get("visible") === "on",
  });
  const display = framing.safeParse({
    family: form.get("family") ?? "", x: form.get("focusX") ?? "50",
    y: form.get("focusY") ?? "50", zoom: form.get("zoom") ?? "100",
  });
  if (!fields.success || !display.success) return "invalid";
  const { name, description, price, stock: quantity, visible } = fields.data;
  const values = [name, description, price, quantity, visible];
  const identity = itemIdentity.safeParse({ id: form.get("id"), revision: form.get("revision") });
  if (form.has("id") && !identity.success) return "invalid";
  const source = form.has("source") ? itemIdentity.safeParse({
    id: form.get("source"), revision: form.get("sourceRevision"),
  }) : null;
  if (source && (!source.success || identity.success || !display.data.family)) return "invalid";
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "access-denied";
    if (source?.success) {
      const current = (await client.query<{family:string;name:string}>(`
        select family, name from ${catalog} where item.id = $1 and item.revision = $2
          and not (${serviceSql}) for update of item
      `, [source.data.id,source.data.revision])).rows[0];
      if (!current || (current.family && current.family !== display.data.family)) return "conflict";
      if (current.name.toLowerCase() === name.toLowerCase() || fields.data.kind === "service") return "invalid";
      if (!current.family) {
        await client.query("update module_catalog_items set revision = revision + 1 where id = $1", [source.data.id]);
        await client.query(`
          insert into module_catalog_display(item_id, family) values ($1,$2)
          on conflict (item_id) do update set family = excluded.family
        `, [source.data.id,display.data.family]);
      }
    }
    const result = identity.success ? await client.query<{ id: string }>(`
      update module_catalog_items set name = $1, description = $2, price_minor = $3,
        in_stock = $4, visible = $5, revision = revision + 1
      where id = $6 and revision = $7 returning id
    `, [...values, identity.data.id, identity.data.revision]) : await client.query<{ id: string }>(`
      insert into module_catalog_items (name, description, price_minor, in_stock, visible)
      values ($1, $2, $3, $4, $5) returning id
    `, values);
    if (!result.rows.length) return "conflict";
    if (form.has("family") || form.has("focusX")) {
      const {family,x,y,zoom} = display.data;
      await client.query(`
        insert into module_catalog_display(item_id, family, focus_x, focus_y, zoom)
        values ($1,$2,$3,$4,$5)
        on conflict (item_id) do update set family = excluded.family, focus_x = excluded.focus_x,
          focus_y = excluded.focus_y, zoom = excluded.zoom
      `, [result.rows[0].id, fields.data.kind === "service" ? "" : family, x, y, zoom]);
    }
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

export async function importProducts(actor: ModuleActor, text: string, visible: boolean) {
  if (actor.role !== "admin" || text.length > 25000) return "invalid";
  const rows = readSheet(text, visible);
  const items = rows.flatMap(row => row.item ? [row.item] : []);
  if (!items.length || items.length !== rows.length) return "invalid";
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return "access-denied";
    // Serialize the short check-and-insert with both independent imports and individual edits.
    await client.query("lock table module_catalog_items in share row exclusive mode");
    const taken = await client.query<{name:string}>(`
      select name from module_catalog_items where lower(translate(btrim(name), $1, $2)) = any($3::text[]) limit 1
    `, [russianUppercase, russianLowercase, items.map(item => item.name.toLowerCase())]);
    if (taken.rows.length) return "Уже есть «" + taken.rows[0].name + "». Переименуйте или уберите строку. Ничего не добавлено.";
    for (const item of items) {
      await client.query(`
        with added as (
          insert into module_catalog_items(name,description,price_minor,in_stock,visible)
          values ($1,'',$2,$3,$4) returning id
        ), classified as (
          insert into module_catalog_kind(item_id,kind) select id,'product' from added
        )
        insert into module_catalog_details(item_id,category,photo) select id,$5,'' from added
      `, [item.name,item.price,item.stock,item.visible,item.category]);
    }
    return "imported";
  });
}

export async function setVisibility(actor: ModuleActor, form: FormData) {
  const identity = itemIdentity.safeParse(Object.fromEntries(form));
  const next = form.get("show");
  if (actor.role !== "admin" || !identity.success || (next !== "yes" && next !== "no")) return "invalid";
  return applyBatch(actor, [identity.data], next === "yes" ? "show" : "hide", "");
}

export async function catalogCounts() {
  return (await pool.query<{ visible: number; hidden: number; available: number }>(`
    select count(*) filter (where visible)::int as visible,
      count(*) filter (where not visible)::int as hidden,
      count(*) filter (where (${sellingSql}) and in_stock > 0)::int as available
    from module_catalog_items item
  `)).rows[0];
}

type StockMember = { name: string | null; id: string; membership: string; allowed: boolean };

export async function stockMembers(actor: ModuleActor): Promise<StockMember[]> {
  if (actor.role !== "admin") return [];
  return (await pool.query<StockMember>(`
    select p.display_name as name, t.max_user_id as id, t.granted_at::text as membership, a.max_user_id is not null as allowed
    from module_team t left join module_team_profiles p using (max_user_id) left join module_stock_access a using (max_user_id)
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
    if (!await lockAdmin(client, actor)) return "access-denied";
    // Lock the same membership as the stock writer. A removal also deletes its grant.
    const member = await client.query(`
      select 1 from module_team where max_user_id = $1 and role = 'staff'
        and granted_at::text = $2 for update
    `, [id, membership]);
    if (!member.rowCount) return "access-denied";
    const changed = await client.query(intent === "allow"
      ? "insert into module_stock_access (max_user_id) values ($1) on conflict do nothing"
      : "delete from module_stock_access where max_user_id = $1", [id]);
    if (changed.rowCount) await logTeam(client, actor, id, intent === "allow"
      ? "Разрешено менять остатки и стоп-лист" : "Снят доступ к остаткам и стоп-листу");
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
    if (!await stockAllowed(client, actor)) return "access-denied";
    const changed = await client.query(`
      update module_catalog_items item set in_stock = $1, revision = revision + 1
      where id = $2 and revision = $3 and not (${serviceSql})
    `, [item.data.stock, item.data.id, item.data.revision]);
    return changed.rowCount === 1 ? "stock-saved" : "conflict";
  });
}

async function stockAllowed(db: Pick<typeof pool, "query">, actor: ModuleActor) {
  if (actor.role !== "staff") return false;
  const member = await db.query(
    "select 1 from module_team where max_user_id = $1 and role = 'staff' for share", [actor.id],
  );
  return Boolean(member.rowCount && (await db.query(accessQuery, [actor.id])).rowCount);
}

const batchAction = z.enum(["show", "hide", "stock", "price", "category", "family", "pause", "resume"]);
type BatchAction = z.infer<typeof batchAction>;
type Identity = z.infer<typeof itemIdentity>;

function selectedRows(form: FormData, key: string, limit: number) {
  const values = form.getAll(key);
  if (values.length > limit) return null;
  const rows: Identity[] = [];
  for (const value of values) {
    if (typeof value !== "string") return null;
    const [id, revision, ...extra] = value.split(":");
    const result = itemIdentity.safeParse({id, revision});
    if (extra.length || !result.success || rows.some(row => row.id === id.toLowerCase())) return null;
    rows.push({id:id.toLowerCase(), revision:result.data.revision});
  }
  return rows;
}

// Lock in stable order. No row is modified until every selected revision has been checked.
async function lockSelection(db: Pick<typeof pool, "query">, rows: Identity[], productsOnly: boolean) {
  const locked = await db.query<Identity & {service:boolean}>(`
    select id, revision, ${serviceSql} as service from module_catalog_items item
    where item.id = any($1::uuid[]) order by id for update
  `, [rows.map(row => row.id)]);
  return locked.rows.length === rows.length && locked.rows.every(row =>
    (!productsOnly || !row.service) && rows.some(input => input.id === row.id && input.revision === row.revision));
}

export async function changeBatch(actor: ModuleActor, form: FormData) {
  const rows = selectedRows(form, "selected", catalogPageSize);
  const action = batchAction.safeParse(form.get("operation"));
  const value = form.get("value") ?? "";
  if (!rows?.length || !action.success || typeof value !== "string") return "invalid";
  return applyBatch(actor,rows,action.data,value.trim());
}

async function applyBatch(actor: ModuleActor, rows: Identity[], operation: BatchAction, value: string) {
  const stop = operation === "pause" || operation === "resume";
  const price = money.safeParse(value);
  const quantity = stock.safeParse(value);
  if ((operation === "price" && !price.success) || (operation === "stock" && !quantity.success)
    || (operation === "category" && value.length > 48) || (operation === "family" && value.length > 120)
    || value.includes("\0") || (operation === "pause" && !z.string().datetime().safeParse(value).success)) return "invalid";
  const ids = rows.map(row => row.id);
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client,actor) && !(stop && await stockAllowed(client,actor))) return "access-denied";
    if (!await lockSelection(client,rows,stop || operation === "family" || operation === "stock")) return "conflict";
    if (operation === "pause" && !(await client.query("select 1 where $1::timestamptz > now()", [value])).rowCount) return "invalid";
    if (stop) {
      await client.query(`
        insert into module_catalog_display(item_id, paused_until)
        select unnest($1::uuid[]), $2::timestamptz
        on conflict (item_id) do update set paused_until=excluded.paused_until
      `, [ids,operation === "pause" ? value : null]);
    } else if (operation === "category") {
      await client.query(`
        insert into module_catalog_details(item_id, category) select unnest($1::uuid[]),$2
        on conflict (item_id) do update set category=excluded.category
      `, [ids,value]);
    } else if (operation === "family") {
      await client.query(`
        insert into module_catalog_display(item_id, family) select unnest($1::uuid[]),$2
        on conflict (item_id) do update set family=excluded.family
      `, [ids,value]);
    }
    await client.query(`
      update module_catalog_items set revision=revision+1,visible=coalesce($2::boolean,visible),
        price_minor=coalesce($3::int,price_minor),in_stock=coalesce($4::int,in_stock)
      where id=any($1::uuid[])
    `, [ids,operation === "show" ? true : operation === "hide" ? false : null,
      operation === "price" ? price.data : null,operation === "stock" ? quantity.data : null]);
    return stop ? "pause-saved" : "saved";
  });
}

export async function extraChoices(actor: ModuleActor, id: string) {
  if (actor.role !== "admin" || !catalogId.safeParse(id).success) return null;
  const main = (await pool.query<Identity & {name:string}>(`
    select id,revision,name from module_catalog_items item where id=$1 and not (${serviceSql})
  `, [id])).rows[0];
  if (!main) return null;
  const options = (await pool.query<Identity & {name:string;price_minor:number;selected:boolean;visible:boolean}>(`
    select item.id,item.revision,item.name,item.price_minor,item.visible,
      exists(select 1 from module_catalog_extras x where x.item_id=$1 and x.extra_id=item.id) as selected
    from module_catalog_items item where item.id<>$1 and not (${serviceSql}) order by selected desc,item.name,item.id
  `, [id])).rows;
  return {main,options};
}

export async function saveExtras(actor: ModuleActor, form: FormData) {
  const main = selectedRows(form,"main",1);
  const extras = selectedRows(form,"extra",20);
  if (!main?.length || !extras || extras.some(row => row.id === main[0].id)) return "invalid";
  return inProjectTransaction(async client => {
    if (!await lockAdmin(client,actor)) return "access-denied";
    if (!await lockSelection(client,[...main,...extras],true)) return "conflict";
    await client.query("delete from module_catalog_extras where item_id=$1",[main[0].id]);
    await client.query("insert into module_catalog_extras(item_id,extra_id) select $1,unnest($2::uuid[])",
      [main[0].id,extras.map(row => row.id)]);
    await client.query("update module_catalog_items set revision=revision+1 where id=$1",[main[0].id]);
    return "extras-saved";
  });
}
