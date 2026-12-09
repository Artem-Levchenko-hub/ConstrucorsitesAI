import { z } from "zod";
import { money } from "@/lib/modular/money";

export const stock = z
  .string()
  .regex(/^\d{1,7}$/)
  .transform(Number)
  .pipe(z.number().max(1_000_000));

export function validPhoto(value: string) {
  if (!value.startsWith("https://")) return false;
  try {
    const url = new URL(value);
    return Boolean(url.hostname) && !url.username && !url.password;
  } catch {
    return false;
  }
}

export const itemFields = z.object({
  kind: z.enum(["auto", "product", "service"]),
  name: z.string().trim().min(1).max(120),
  description: z.string().trim().max(1200),
  category: z.string().trim().max(48),
  photo: z
    .string()
    .trim()
    .max(2048)
    .refine((value) => !value || validPhoto(value)),
  price: money,
  stock,
  visible: z.boolean(),
});

const errors: Record<string, string> = {
  name: "Укажите название до 120 символов",
  price: "Проверьте цену в рублях",
  stock: "Укажите целый остаток от 0 до 1 000 000",
  category: "Сократите категорию до 48 символов",
};

// Accept spreadsheet paste (including mixed tab/semicolon rows) and quoted CSV.
// Detect the separator outside quotes so Russian decimal commas stay in the price.
function records(text: string) {
  const rows: { line: number; cells: string[]; bad: boolean }[] = [];
  let line = 1,
    start = 1,
    raw = "",
    quoted = false;
  function split() {
    if (!raw.trim()) return;
    let quote = false,
      tabs = false,
      semicolon = false;
    for (const c of raw) {
      if (c === '"') quote = !quote;
      if (!quote && c === "\t") tabs = true;
      if (!quote && c === ";") semicolon = true;
    }
    const separator = tabs ? "\t" : semicolon ? ";" : ",";
    const cells: string[] = [];
    let value = "",
      inside = false,
      closed = false,
      bad = raw.includes("\0");
    for (let i = 0; i < raw.length; i++) {
      const c = raw[i];
      if (inside) {
        if (c !== '"') value += c;
        else if (raw[i + 1] === '"') {
          value += '"';
          i++;
        } else {
          inside = false;
          closed = true;
        }
      } else if (c === separator) {
        cells.push(value.trim());
        value = "";
        closed = false;
      } else if (c === '"' && !value.trim() && !closed) inside = true;
      else {
        if (c === '"' || (closed && c.trim())) bad = true;
        value += c;
      }
    }
    cells.push(value.trim());
    rows.push({ line: start, cells, bad: bad || inside });
  }
  for (const c of text.replace(/^\uFEFF/, "").replace(/\r\n?/g, "\n")) {
    if (c === '"') quoted = !quoted;
    if (c === "\n") {
      line++;
      if (!quoted) {
        split();
        raw = "";
        start = line;
        continue;
      }
    }
    raw += c;
  }
  split();
  return rows;
}

export function readSheet(text: string, visible: boolean) {
  if (text.length > 25000) return [];
  const lines = records(text);
  const first = lines[0];
  if (
    first &&
    !first.bad &&
    /^(название|name)$/i.test(first.cells[0]) &&
    /^(цена(?:,? ₽)?|price)$/i.test(first.cells[1]) &&
    /^(остаток|stock)$/i.test(first.cells[2]) &&
    (first.cells.length === 3 || (first.cells.length === 4 && /^(категория|category)$/i.test(first.cells[3])))
  )
    lines.shift();
  if (!lines.length || lines.length > 100) return [];
  const names = new Set<string>();
  return lines.map(({ cells, line, bad }) => {
    const [name, price, stock, category = ""] = cells;
    const parsed = itemFields.safeParse({
      name,
      price,
      stock,
      category,
      visible,
      kind: "product",
      description: "",
      photo: "",
    });
    const key = name.toLowerCase();
    const duplicate = names.has(key);
    names.add(key);
    const error =
      bad || cells.length < 3 || cells.length > 4
        ? "Проверьте кавычки и количество столбцов. Нужно 3 или 4."
        : duplicate
          ? "Название повторяется"
          : parsed.success
            ? ""
            : (errors[String(parsed.error.issues[0].path[0])] ?? "Проверьте строку");
    return { line, name, error, item: parsed.success && !error ? parsed.data : null };
  });
}
