import { z } from "zod";
import { pool } from "@/lib/db";
import { money } from "@/lib/modular/money";

export type CatalogItem = {
  id: string;
  name: string;
  description: string;
  price_minor: number;
  in_stock: number;
  visible: boolean;
  revision: number;
};

const columns = "id, name, description, price_minor, in_stock, visible, revision";
const catalogId = z.string().uuid();
const stock = z.string().regex(/^\d{1,7}$/).transform(Number).pipe(z.number().max(1_000_000));

const itemFields = z.object({
  name: z.string().trim().min(1).max(120),
  description: z.string().trim().max(1200),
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

export async function listCatalog(includeHidden: boolean, after: string, search: string, visibility: "all" | "visible" | "hidden"): Promise<CatalogItem[]> {
  const cursor = catalogId.safeParse(after);
  const result = await pool.query<CatalogItem>(`
    select ${columns} from module_catalog_items
    where ($1::boolean or visible) and ($2::uuid is null or id > $2::uuid)
      and ($3 = '' or strpos(lower(translate(name || ' ' || description, $5, $6)), $3) > 0)
      and ($4 = 'all' or visible = ($4 = 'visible'))
    order by id limit ${catalogPageSize + 1}
  `, [
    includeHidden, cursor.success ? cursor.data : null, search.toLowerCase(), includeHidden ? visibility : "all",
    russianUppercase, russianLowercase,
  ]);
  return result.rows;
}

export async function getVisibleCatalogItem(id: string): Promise<CatalogItem | null> {
  const key = catalogId.safeParse(id);
  if (!key.success) return null;
  const result = await pool.query<CatalogItem>(`
    select ${columns} from module_catalog_items where id = $1::uuid and visible
  `, [key.data]);
  return result.rows[0] ?? null;
}

export async function saveCatalogItem(form: FormData): Promise<"saved" | "invalid" | "conflict"> {
  const fields = itemFields.safeParse({
    name: form.get("name"), description: form.get("description"),
    price: form.get("price"), stock: form.get("stock"), visible: form.get("visible") === "on",
  });
  if (!fields.success) return "invalid";
  const { name, description, price, stock: quantity, visible } = fields.data;
  const values = [name, description, price, quantity, visible];
  if (!form.has("id")) {
    await pool.query(`
      insert into module_catalog_items (name, description, price_minor, in_stock, visible)
      values ($1, $2, $3, $4, $5)
    `, values);
    return "saved";
  }
  const identity = itemIdentity.safeParse({ id: form.get("id"), revision: form.get("revision") });
  if (!identity.success) return "invalid";
  const result = await pool.query(`
    update module_catalog_items set name = $1, description = $2, price_minor = $3,
      in_stock = $4, visible = $5, revision = revision + 1
    where id = $6 and revision = $7
  `, [...values, identity.data.id, identity.data.revision]);
  return result.rowCount === 1 ? "saved" : "conflict";
}
