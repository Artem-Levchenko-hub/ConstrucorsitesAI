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
  const id = String(form.get("user") ?? "").trim();
  const requested = form.get("role");
  const owner = actor.id === "preview";
  const finish = (team: string) => redirect(sectionHref("team", { team }, "module-team"));
  if (!/^[1-9][0-9]{0,18}$/.test(id) || id === actor.id) return finish("invalid");
  const changed = await inProjectTransaction(async client => {
    if (requested === "remove") {
      const result = await client.query(`
        delete from module_team where max_user_id = $1 and ($2 or role = 'staff')
          and granted_at::text = $3 and role = $4
      `, [id, owner, form.get("membership"), form.get("previous")]);
      return result.rowCount;
    }
    if (requested !== "staff" && !(owner && requested === "admin")) return 0;
    const updated = await client.query(`
      insert into module_team (max_user_id, role) values ($1, $2)
      on conflict (max_user_id) do update set role = excluded.role, granted_at = now()
      where $3 and module_team.role <> excluded.role
    `, [id, requested, owner]);
    if (updated.rowCount && installed.install_order.some(name => name === "catalog")) {
      await client.query("delete from module_stock_access where max_user_id = $1", [id]);
    }
    return updated.rowCount;
  });
  finish(changed ? "updated" : "unchanged");
}

export async function ModuleTeam({ actor, status, page }: { actor: ModuleActor; status: unknown; page: unknown }) {
  if (actor.role !== "admin") return null;
  const current = typeof page === "string" && /^[1-9]\d{0,6}$/.test(page) ? Number(page) : 1;
  const size = 25;
  const link = (n: number) => sectionHref("team", { page: String(n) });
  const members = await pool.query<{ max_user_id: string; role: "admin" | "staff"; membership: string }>(
    "select max_user_id, role, granted_at::text as membership from module_team order by granted_at, max_user_id limit $1 offset $2",
    [size + 1, (current - 1) * size],
  );
  return <section id="module-team" className={styles.section} aria-labelledby="module-team-title">
    <h2 id="module-team-title">Команда</h2>
    <p>Попросите сотрудника открыть приложение в MAX и прислать номер из раздела «Мой профиль» вверху экрана.</p>
    {status === "updated" && <p role="status">Доступы обновлены.</p>}
    {status === "invalid" && <p role="alert">Укажите MAX ID другого человека.</p>}
    {status === "unchanged" && <p role="status">Доступ не изменился. Проверьте текущую роль участника. Права администратора меняет владелец в Yleum.</p>}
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
    <ul className={styles.list}>{members.rows.slice(0, size).map(member => <li className={styles.item} key={member.max_user_id}>
      <h3>MAX ID {member.max_user_id}{actor.id === member.max_user_id && " · вы"}</h3><p>{member.role === "admin" ? "Администратор" : "Сотрудник"}</p>
      {(actor.id === "preview" || member.role === "staff") && <Editor label="Снять доступ" title={`Снять доступ у ${member.max_user_id}?`}>
        <form className={styles.form} action={updateMember}>
        <input type="hidden" name="user" value={member.max_user_id} />
        <input type="hidden" name="membership" value={member.membership} />
        <input type="hidden" name="previous" value={member.role} />
        <p>Участник потеряет доступ к рабочим разделам. Его история сохранится.</p>
        <button type="submit" name="role" value="remove">Подтвердить снятие доступа</button>
        </form></Editor>}
    </li>)}</ul>
    {(current > 1 || members.rows.length > size) && <nav className={styles.pagination} aria-label="Страницы команды">
      {current > 1 && <a href={link(current - 1)}>Назад</a>}
      {members.rows.length > size && <a href={link(current + 1)}>Дальше</a>}
    </nav>}
  </section>;
}
