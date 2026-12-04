import { Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { MapPin, Phone, Clock3 } from "lucide-react";
import { z } from "zod";
import { pool } from "@/lib/db";
import { requireModuleAdmin } from "./actor";
import installed from "./composition.json";
import styles from "@/app/module-app.module.css";

const fields = z.object({
  address: z.string().trim().max(180),
  hours: z.string().trim().max(160),
  phone: z.string().trim().max(32).regex(/^(?:\+?[0-9 ()-]{5,32})?$/),
});

async function saveCafe(form: FormData) {
  "use server";
  await requireModuleAdmin();
  if (installed.composition.preset !== "cafe") return;
  const result = fields.safeParse(Object.fromEntries(form));
  if (!result.success) redirect("/?place=invalid#place");
  const { address, hours, phone } = result.data;
  await pool.query(`insert into module_cafe_profile (address,hours,phone) values ($1,$2,$3)
    on conflict (singleton) do update set address=excluded.address,hours=excluded.hours,phone=excluded.phone`,
    [address, hours, phone]);
  redirect("/?place=saved#place");
}

export async function CafePlace({ edit, status }: { edit: boolean; status?: string | string[] }) {
  const { rows } = await pool.query<z.infer<typeof fields>>("select address,hours,phone from module_cafe_profile where singleton");
  const { address, hours, phone } = rows[0] ?? { address: "", hours: "", phone: "" };
  if (edit) return <Editor id="place" initial={status === "invalid"}
    label={status === "saved" ? "Контакты сохранены · изменить" : address ? "Адрес, часы и связь" : "Указать адрес и часы работы"}>
    {status === "invalid" && <p role="status">Проверьте номер телефона и длину полей.</p>}
    <form action={saveCafe} className={styles.form}>
      <label>Где забрать заказ или найти кафе<input name="address" defaultValue={address} maxLength={180} /></label>
      <label>Часы работы<input name="hours" defaultValue={hours} maxLength={160} placeholder="Ежедневно с 8 до 21" /></label>
      <label>Телефон для гостей<input type="tel" name="phone" defaultValue={phone} maxLength={32}
        pattern="[+]?[0-9 \(\)\-]{5,32}" title="Введите номер с кодом города или страны" /></label>
      <small>Гости увидят только заполненные поля.</small>
      <button type="submit">Сохранить контакты</button>
    </form>
  </Editor>;
  if (!address && !hours && !phone) return null;
  return <address className={styles.place}>
    {address && <span><MapPin aria-hidden="true" />{address}</span>}
    {hours && <span><Clock3 aria-hidden="true" />{hours}</span>}
    {phone && <a href={"tel:" + phone.replace(/[^+0-9]/g, "")}><Phone aria-hidden="true" />{phone}</a>}
  </address>;
}
