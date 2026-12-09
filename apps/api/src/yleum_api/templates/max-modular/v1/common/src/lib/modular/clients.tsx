import Link from "next/link";
import { redirect } from "next/navigation";
import { pool } from "@/lib/db";
import { requireModuleAdmin, type ModuleViewProps } from "./actor";
import { lockAdmin } from "./access";
import { inProjectTransaction } from "./transaction";
import { sectionHref } from "./navigation";
import installed from "./composition.json";
import { LocalTime } from "./controls";
import styles from "@/app/module-app.module.css";

const modules: readonly string[] = installed.install_order;
const history = [
  modules.includes("cart") &&
    `select o.customer_id,o.id,o.created_at,'order' as kind,'Заказ' as title,
    case when c.order_id is null then o.status else 'cancelled' end as status,o.id as target
    from module_orders o left join module_order_cancellations c on c.order_id=o.id`,
  modules.includes("booking") &&
    `select b.customer_id,b.id,b.created_at,'visit' as kind,s.service||' · '||
    to_char(s.starts_at at time zone s.time_zone,'DD.MM.YYYY HH24:MI') as title,b.status,s.id as target
    from module_bookings b join module_booking_slots s on s.id=b.slot_id`,
  modules.includes("requests") &&
    `select s.owner_id as customer_id,s.id,r.created_at,'request' as kind,s.title,r.status,s.id as target
    from module_form_requests r join module_form_submissions s on s.id=r.submission_id`,
  modules.includes("resources") &&
    `select customer_id,id,created_at,'rental' as kind,resource_name as title,status,id as target
    from module_resource_reservations`,
]
  .filter(Boolean)
  .join(" union all ");
const href = (data: Record<string, string> = {}) => sectionHref("team", { clients: "1", ...data });
const states: Record<string, string> = {
  submitted: "Принят",
  ready: "К выдаче",
  collected: "Выдан",
  cancelled: "Отменено",
  booked: "Бронь",
  completed: "Завершено",
  new: "Новая",
  in_progress: "В работе",
};
export function ClientLink() {
  return history ? (
    <Link className={styles.teamLink} prefetch={false} href={href()}>
      Клиенты · история обращений →
    </Link>
  ) : null;
}
async function save(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const id = String(form.get("id")),
    revision = Number(form.get("revision"));
  const name = String(form.get("name") ?? "").trim(),
    note = String(form.get("note") ?? "").trim();
  if (!history || !id || name.length > 80 || note.length > 800 || !Number.isSafeInteger(revision))
    redirect(href({ result: "invalid" }));
  const ok = await inProjectTransaction(async (db) => {
    if (!(await lockAdmin(db, actor))) return false;
    if (!(await db.query("select 1 from (" + history + ") h where customer_id=$1 limit 1", [id])).rowCount)
      return false;
    const r =
      revision === 0
        ? await db.query(
            "insert into module_customer_notes(customer_id,name,note,editor) values($1,$2,$3,$4) on conflict do nothing",
            [id, name, note, actor.id],
          )
        : await db.query(
            "update module_customer_notes set name=$2,note=$3,editor=$4,revision=revision+1,updated_at=now() where customer_id=$1 and revision=$5",
            [id, name, note, actor.id, revision],
          );
    return r.rowCount === 1;
  });
  redirect(href({ id, result: ok ? "saved" : "stale" }));
}
type Event = { id: string; target: string; kind: string; title: string; status: string; created_at: Date };
function destination(e: Event) {
  if (e.kind === "visit") return sectionHref("booking", { filter: "schedule", focus: e.target });
  if (e.kind === "order") return sectionHref(modules.includes("orders") ? "orders" : "cart", { order: e.id });
  return sectionHref(e.kind === "request" ? "requests" : "resources");
}
export async function Clients({ actor, query }: ModuleViewProps) {
  if (actor.role !== "admin" || !history) return null;
  const id = typeof query.id === "string" ? query.id : "",
    q = typeof query.q === "string" ? query.q.trim().slice(0, 80) : "";
  const page = Math.max(1, Math.min(100000, Number.parseInt(String(query.page), 10) || 1));
  const params = { q, ...(id ? { id } : {}) };
  const rows = (
    await pool.query<{
      customer_id: string;
      name: string;
      note: string;
      revision: number;
      count: string;
      last: Date;
    }>(
      `
    with people as (select customer_id,count(*) as count,max(created_at) as last from (${history}) events group by customer_id)
    select p.*,n.name,n.note,n.revision from people p left join module_customer_notes n using(customer_id)
    where ($1='' or p.customer_id=$1) and ($1<>'' or strpos(lower(coalesce(n.name,'')||' '||p.customer_id),lower($2))>0)
    order by last desc,p.customer_id limit 21 offset $3`,
      [id, q, id ? 0 : (page - 1) * 20],
    )
  ).rows;
  const person = id ? rows[0] : undefined;
  const events = person
    ? (
        await pool.query<Event>(
          `select * from (${history}) events where customer_id=$1 order by created_at desc,id limit 21 offset $2`,
          [id, (page - 1) * 20],
        )
      ).rows
    : [];
  return (
    <section className={styles.section}>
      <Link href={id ? href({ q }) : sectionHref("team")}>{id ? "← Все клиенты" : "← Команда"}</Link>
      <h2>{person?.name || (person ? "Клиент MAX " + id : "Клиенты")}</h2>
      {query.result === "saved" && <p role="status">Карточка сохранена</p>}
      {(query.result === "stale" || query.result === "invalid") && (
        <p role="alert">Обновите карточку и проверьте данные перед сохранением.</p>
      )}
      {person ? (
        <>
          <small>
            MAX {id} · обращений {person.count}
          </small>
          <form className={styles.form} action={save} key={person.revision ?? 0}>
            <input type="hidden" name="id" value={id} />
            <input type="hidden" name="revision" value={person.revision ?? 0} />
            <label>
              Как обращаться
              <input name="name" maxLength={80} defaultValue={person.name ?? ""} />
            </label>
            <label>
              Заметка для администраторов
              <textarea
                name="note"
                maxLength={800}
                rows={3}
                defaultValue={person.note ?? ""}
                placeholder="Например, предпочитает утреннюю запись"
              />
            </label>
            <button type="submit">Сохранить карточку</button>
          </form>
          <h3 className={styles.historyTitle}>История обращений</h3>
          {events.slice(0, 20).map((e) => (
            <Link className={styles.clientEvent} key={e.kind + e.id} href={destination(e)} prefetch={false}>
              <strong>
                {e.title} · {states[e.status] ?? "Открыть"}
              </strong>
              <small>
                № {e.id.slice(0, 8)} · <LocalTime iso={e.created_at.toISOString()} />
              </small>
            </Link>
          ))}
        </>
      ) : (
        <>
          <form className={styles.form} method="get" action="/">
            <input type="hidden" name="section" value="team" />
            <input type="hidden" name="clients" value="1" />
            <label>
              Имя или MAX ID
              <input name="q" type="search" maxLength={80} defaultValue={q} />
            </label>
            <button>Найти</button>
          </form>
          {!rows.length && (
            <p>{q || id ? "Клиент не найден" : "Здесь появятся клиенты после первого обращения."}</p>
          )}
          {rows.slice(0, 20).map((r) => (
            <Link
              key={r.customer_id}
              className={styles.teamLink}
              href={href({ id: r.customer_id, q })}
              prefetch={false}
            >
              <strong>{r.name || "MAX " + r.customer_id}</strong>
              <span>Обращений · {r.count} →</span>
            </Link>
          ))}
        </>
      )}
      {page > 1 && <Link href={href({ ...params, page: String(page - 1) })}>Новее</Link>}
      {(person ? events : rows).length > 20 && (
        <Link href={href({ ...params, page: String(page + 1) })}>Раньше</Link>
      )}
    </section>
  );
}
