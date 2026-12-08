import { Choices, Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { pool } from "@/lib/db";
import { requireModuleAdmin, type ModuleActor } from "@/lib/modular/actor";
import installed from "./composition.json";
import { inProjectTransaction } from "./transaction";
import { sectionHref } from "@/lib/modular/navigation";
import styles from "@/app/module-app.module.css";

async function saveProfile(form: FormData) {
  "use server";
  const actor = await requireModuleAdmin();
  const id = String(form.get("user") ?? "");
  const name = String(form.get("displayName") ?? "").trim();
  const position = String(form.get("position") ?? "").trim();
  const done = (team: string) => redirect(sectionHref("team", { team }, "module-team"));
  if ((!name && position) || name.length > 64 || position.length > 64 || /[\r\n]/.test(name + position)) return done("badProfile");
  const changed = await inProjectTransaction(async client => {
    const member = await client.query("select role from module_team where max_user_id=$1 and granted_at::text=$2 for update",
      [id, form.get("membership")]);
    if (!member.rowCount || (actor.id !== "preview" && actor.id !== id && member.rows[0].role !== "staff")) return false;
    const profile = await client.query("select changed_at::text as version from module_team_profiles where max_user_id=$1", [id]);
    if ((profile.rows[0]?.version ?? "") !== form.get("version")) return false;
    if (name) {
      await client.query(`insert into module_team_profiles(max_user_id, display_name, position_name) values ($1,$2,$3)
        on conflict(max_user_id) do update set display_name=excluded.display_name,
          position_name=excluded.position_name, changed_at=clock_timestamp()`, [id, name, position]);
    } else await client.query("delete from module_team_profiles where max_user_id=$1", [id]);
    return true;
  });
  done(changed ? "profile" : "stale");
}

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
  const members = await pool.query<{ max_user_id: string; role: "admin" | "staff"; membership: string; display_name: string | null; position_name: string | null; version: string | null }>(
    `select max_user_id, role, granted_at::text as membership, display_name, position_name, changed_at::text as version
     from module_team left join module_team_profiles using (max_user_id)
     order by granted_at, max_user_id limit $1 offset $2`,
    [size + 1, (current - 1) * size],
  );
  return <section id="module-team" className={styles.section} aria-labelledby="module-team-title">
    <h2 id="module-team-title">Команда</h2>

    {status === "profile" && <p role="status">Карточка сотрудника обновлена.</p>}
    {status === "stale" && <p role="status">Карточку уже изменили. Проверьте данные и повторите правку.</p>}
    {status === "badProfile" && <p role="alert">Укажите имя для должности. В каждом поле можно ввести до 64 символов.</p>}
    {status === "updated" && <p role="status">Доступы обновлены.</p>}
    {status === "invalid" && <p role="alert">Укажите MAX ID другого человека.</p>}
    {status === "unchanged" && <p role="status">Доступ не изменился. Проверьте текущую роль участника. Права администратора меняет владелец в Yleum.</p>}
    <div className={styles.tools}>
    <Editor label="Добавить участника" primary>
    <p>Попросите сотрудника открыть приложение в MAX и прислать номер из раздела «Мой профиль» вверху экрана.</p>
    <form className={styles.form} action={updateMember}>
      <label>MAX ID участника<input name="user" inputMode="numeric" pattern="[1-9][0-9]{0,18}" required /></label>
      {actor.id === "preview" ? <Choices label="Доступ" name="role" initial="staff"
        options={[["staff","Сотрудник"],["admin","Администратор"]]} /> : <input type="hidden" name="role" value="staff" />}
      <small>Сотрудник работает со своей сменой.{actor.id === "preview" && " Администратор также управляет настройками и командой."}</small>
      <button type="submit">Сохранить доступ</button>
    </form>
    </Editor>
    {installed.install_order.some(id => id === "catalog") &&
      <a className={styles.secondary} href={sectionHref("catalog",{access:"1"})}>Кто меняет остатки</a>}
    </div>
    {!members.rows.length && <p>Пока вы работаете одни. Чтобы добавить сотрудника, понадобится его числовой MAX ID.</p>}
    <ul className={styles.list}>{members.rows.slice(0, size).map(member => <li className={styles.item} key={member.max_user_id}>
      <h3>{member.display_name || `MAX ID ${member.max_user_id}`}{actor.id === member.max_user_id && " · вы"}</h3>
      <p>{member.position_name && `${member.position_name} · `}{member.role === "admin" ? "Администратор" : "Сотрудник"}</p>
      {member.display_name && <small>MAX ID {member.max_user_id}</small>}
      {(actor.id === "preview" || actor.id === member.max_user_id || member.role === "staff") &&
        <Editor label={member.display_name ? "Изменить карточку" : "Добавить имя"} title="Карточка сотрудника">
          <form action={saveProfile} className={styles.form}>
            <input type="hidden" name="user" value={member.max_user_id} />
            <input type="hidden" name="membership" value={member.membership} />
            <input type="hidden" name="version" value={member.version ?? ""} />
            <label>Имя для клиентов<input name="displayName" maxLength={64} defaultValue={member.display_name ?? ""} placeholder="Анна" /></label>
            <label>Должность или специализация<input name="position" maxLength={64} defaultValue={member.position_name ?? ""} placeholder="Мастер" /></label>
            <small>Имя и должность видны в расписании. Права доступа сохранятся. Чтобы убрать подпись, очистите оба поля.</small>
            <button type="submit">Сохранить карточку</button>
          </form>
        </Editor>}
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
