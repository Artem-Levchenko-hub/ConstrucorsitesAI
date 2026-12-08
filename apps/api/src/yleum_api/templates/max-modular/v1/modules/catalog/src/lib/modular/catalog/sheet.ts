import { z } from "zod";
import { money } from "@/lib/modular/money";

export const stock = z.string().regex(/^\d{1,7}$/).transform(Number).pipe(z.number().max(1_000_000));

export const itemFields = z.object({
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

const errors: Record<string,string> = {
  name: "Укажите название до 120 символов", price: "Проверьте цену в рублях",
  stock: "Укажите целый остаток от 0 до 1 000 000", category: "Сократите категорию до 48 символов",
};

export function readSheet(text: string, visible: boolean) {
  const lines = text.split(/\r?\n/).map((text,index) => ({text, line:index+1})).filter(row => row.text.trim());
  if (!lines.length || lines.length > 100 || text.length > 25000) return [];
  const names = new Set<string>();
  return lines.map(({text, line}) => {
    const cells = text.split(text.includes("\t") ? "\t" : ";").map(s => s.trim());
    const [name, price, stock, category = ""] = cells;
    const parsed = itemFields.safeParse({name, price, stock, category, visible, kind:"product", description:"", photo:""});
    const key = name.toLowerCase();
    const duplicate = names.has(key);
    names.add(key);
    const error = cells.length < 3 || cells.length > 4 || text.includes('"') || text.includes("\0")
      ? "Нужны 3 или 4 столбца без двойных кавычек"
      : duplicate ? "Название повторяется" : parsed.success ? "" : errors[String(parsed.error.issues[0].path[0])] ?? "Проверьте строку";
    return {line, name, error, item:parsed.success && !error ? parsed.data : null};
  });
}
