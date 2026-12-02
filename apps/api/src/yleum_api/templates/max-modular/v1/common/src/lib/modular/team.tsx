import { redirect } from "next/navigation";
import { pool } from "@/lib/db";
import { requireModuleAdmin, type ModuleActor } from "@/lib/modular/actor";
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
    await pool.query(`insert into module_team (max_user_id, role) values ($1,$2)
      on conflict (max_user_id) do update set role = excluded.role where $3 or module_team.role = 'staff'`,
    [id, requested, isOwnerPreview]);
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
    <form className={styles.form} action={updateMember}>
      <label>MAX ID участника<input name="user" inputMode="numeric" pattern="[1-9][0-9]{0,18}" required /></label>
      <label>Роль<select name="role" defaultValue="staff">
        <option value="staff">Сотрудник</option>
        {actor.id === "preview" && <option value="admin">Администратор</option>}
      </select></label>
      <button type="submit">Сохранить доступ</button>
    </form>
    <ul className={styles.list}>{members.rows.map(member => <li className={styles.item} key={member.max_user_id}>
      <h3>{member.max_user_id}</h3><p>{member.role === "admin" ? "Администратор" : "Сотрудник"}</p>
      {(actor.id === "preview" || member.role === "staff") && <form className={styles.form} action={updateMember}>
        <input type="hidden" name="user" value={member.max_user_id} />
        <button type="submit" name="role" value="remove">Снять доступ</button>
      </form>}
    </li>)}</ul>
  </section>;
}
