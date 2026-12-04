import { Choices, Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { pool } from "@/lib/db";
import { requireModuleAdmin, type ModuleActor } from "@/lib/modular/actor";
import installed from "./composition.json";
import { inProjectTransaction } from "./transaction";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";

async function updateMember(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const id = form.get("user");
  const requested = form.get("role");
  if (typeof id !== "string" || !/^[1-9][0-9]{0,18}$/.test(id) || id === actor.id) return;
  const isOwnerPreview = actor.id === "preview";
  if (requested === "remove") {
    await pool.query("delete from module_team where max_user_id = $1 and ($2 or role = 'staff')", [id, isOwnerPreview]);
  } else if (requested === "staff" || (requested === "admin" && isOwnerPreview)) {
    await inProjectTransaction(async client => {
      const updated = await client.query(`insert into module_team (max_user_id, role) values ($1,$2)
      on conflict (max_user_id) do update set role = excluded.role where $3 or module_team.role = 'staff'`,
      [id, requested, isOwnerPreview]);
      if (updated.rowCount && requested === "admin" && installed.install_order.some(id => id === "catalog")) {
        await client.query("delete from module_stock_access where max_user_id = $1", [id]);
      }
    });
  }
  redirect(sectionHref("team", { team: "updated" }, "module-team"));
}

export async function ModuleTeam({ actor, saved }: { actor: ModuleActor; saved: boolean }) {
  if (actor.role !== "admin") return null;
  const members = await pool.query<{ max_user_id: string; role: "admin" | "staff" }>(
    "select max_user_id, role from module_team order by granted_at limit 200",
  );
  return <section id="module-team" className={styles.section} aria-labelledby="module-team-title">
    <h2 id="module-team-title">Команда</h2>
    {saved && <p role="status">Доступы обновлены.</p>}
    <Editor label="Добавить участника" primary>
    <form className={styles.form} action={updateMember}>
      <label>MAX ID участника<input name="user" inputMode="numeric" pattern="[1-9][0-9]{0,18}" required /></label>
      {actor.id === "preview" ? <Choices label="Доступ" name="role" initial="staff"
        options={[["staff","Сотрудник"],["admin","Администратор"]]} /> : <input type="hidden" name="role" value="staff" />}
      <small>Сотрудник работает со своей сменой.{actor.id === "preview" && " Администратор также управляет настройками и командой."}</small>
      <button type="submit">Сохранить доступ</button>
    </form>
    </Editor>
    {!members.rows.length && <p>Пока вы работаете одни. Чтобы добавить сотрудника, понадобится его числовой MAX ID.</p>}
    <ul className={styles.list}>{members.rows.map(member => <li className={styles.item} key={member.max_user_id}>
      <h3>{member.max_user_id}</h3><p>{member.role === "admin" ? "Администратор" : "Сотрудник"}</p>
      {(actor.id === "preview" || member.role === "staff") && <Editor label="Снять доступ" title={`Снять доступ у ${member.max_user_id}?`}>
        <form className={styles.form} action={updateMember}>
        <input type="hidden" name="user" value={member.max_user_id} />
        <p>Участник потеряет доступ к рабочим разделам. Его история сохранится.</p>
        <button type="submit" name="role" value="remove">Подтвердить снятие доступа</button>
        </form></Editor>}
    </li>)}</ul>
  </section>;
}
