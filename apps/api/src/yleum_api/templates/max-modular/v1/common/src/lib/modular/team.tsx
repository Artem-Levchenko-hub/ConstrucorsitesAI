import { Choices, Editor } from "@/lib/modular/controls";
import { redirect } from "next/navigation";
import { pool } from "@/lib/db";
import { requireModuleAdmin, type ModuleActor } from "@/lib/modular/actor";
import { lockAdmin, logTeam, areas, installedAreas as areasFor } from "./access";
import { decideInvite, saveLimits, updateMember } from "./team-actions";
import { InviteForm } from "./invitations";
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
  if (name.includes("\0") || position.includes("\0") || (!name && position) || name.length > 64 || position.length > 64 || /[\r\n]/.test(name + position)) return done("badProfile");
  const changed = await inProjectTransaction(async client => {
    if (!await lockAdmin(client, actor)) return false;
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
    await logTeam(client,actor,id,"Изменена карточка");
    return true;
  });
  done(changed ? "profile" : "stale");
}

export async function ModuleTeam({ actor, status, page }: { actor: ModuleActor; status: unknown; page: unknown }) {
  if (actor.role !== "admin") return null;
  const current = typeof page === "string" && /^[1-9]\d{0,6}$/.test(page) ? Number(page) : 1;
  const size = 25;
  const link = (n: number) => sectionHref("team", { page: String(n) });
  const installedAreas = areasFor(installed.install_order);
  const catalog = installed.install_order.some(id => id === "catalog");
  const invites = await pool.query<{id:string;label:string;applicant:string|null;remaining:number}>(
    `select id,label,applicant,ceil(extract(epoch from expires_at-now())/60)::int as remaining
     from module_team_invites i where closed_at is null and expires_at>now()
       and (issuer='preview' or exists (select 1 from module_team t where t.max_user_id=i.issuer and t.role='admin' and t.granted_at<=i.created_at))
     order by applicant is null,created_at desc`);
  const history=await pool.query<{actor:string;subject:string;action:string;created_at:Date}>(
    "select actor,subject,action,created_at from module_team_log order by created_at desc,id desc limit 100");
  const members = await pool.query<{ limits:string[]; max_user_id: string; role: "admin" | "staff"; membership: string; display_name: string | null; position_name: string | null; version: string | null }>(
    `select max_user_id, role, granted_at::text as membership, display_name, position_name, changed_at::text as version,
       array(select area from module_staff_limits l where l.max_user_id=module_team.max_user_id order by area) as limits
     from module_team left join module_team_profiles using (max_user_id)
     order by granted_at desc, max_user_id limit $1 offset $2`,
    [size + 1, (current - 1) * size],
  );
  return <section id="module-team" className={styles.section} aria-labelledby="module-team-title">
    <h2 id="module-team-title">Команда</h2>

    {status === "profile" && <p role="status">Карточка сотрудника обновлена.</p>}
    {status === "stale" && <p role="status">Данные изменились или срок приглашения истёк. Проверьте текущий доступ.</p>}
    {status === "badProfile" && <p role="alert">Укажите имя для должности. В каждом поле можно ввести до 64 символов.</p>}
    {status === "updated" && <p role="status">Доступы обновлены.</p>}
    {status === "invalid" && <p role="alert">Укажите MAX ID другого человека.</p>}
    {status === "unchanged" && <p role="status">Доступ не изменился. Проверьте текущую роль участника. Права администратора меняет владелец в Yleum.</p>}
    <div className={styles.tools}>
    <Editor label="Пригласить сотрудника" primary><InviteForm/></Editor>
    <Editor label="Добавить участника" title="Добавить по MAX ID">
    <p>Попросите сотрудника открыть приложение в MAX и прислать номер из раздела «Мой профиль» вверху экрана.</p>
    <form className={styles.form} action={updateMember}>
      <label>MAX ID участника<input name="user" inputMode="numeric" pattern="[1-9][0-9]{0,18}" required /></label>
      {actor.id === "preview" ? <Choices label="Доступ" name="role" initial="staff"
        options={[["staff","Сотрудник"],["admin","Администратор"]]} /> : <input type="hidden" name="role" value="staff" />}
      <small>Новый сотрудник сможет просматривать рабочие разделы. Разрешите нужные действия в его карточке.{actor.id === "preview" && " Администратор сразу получит доступ к настройкам, рабочим операциям и команде."}</small>
      <button type="submit">Сохранить доступ</button>
    </form>
    </Editor>
    {installed.install_order.some(id => id === "catalog") &&
      <a className={styles.secondary} href={sectionHref("catalog",{access:"1"})}>Кто меняет остатки</a>}
    </div>
    {status==="joined" && <p role="status">Сотруднику открыт просмотр. Разрешить действия можно в его карточке или в настройках подключённого модуля.</p>}
    {status==="revoked" && <p role="status">Приглашение отозвано.</p>}
    {invites.rows.length>0 && <><h3>Приглашения</h3><ul className={styles.list}>{invites.rows.map(row=>
      <li key={row.id} className={styles.item}><strong>{row.label}</strong>
        <p>{row.applicant ? "Сверьте MAX ID с сотрудником перед подтверждением" : "Ждём ответ сотрудника"} · осталось {Math.floor(row.remaining/60)} ч {row.remaining%60} мин</p>
        <form action={decideInvite} className={styles.form}>
          <input type="hidden" name="invite" value={row.id}/>
          {row.applicant && <><input type="hidden" name="applicant" value={row.applicant}/>
            <button name="decision" value="approve">Добавить сотрудника · {row.applicant}</button></>}
          <button name="decision" value="cancel">Отозвать приглашение</button>
        </form></li>)}</ul></>}
    {!members.rows.length && <p>Вы пока работаете одни. Пригласите сотрудника или добавьте его по MAX ID.</p>}
    <Editor label="История доступа" title="Последние 100 изменений">
      {history.rows.length===0 && <p>Изменений пока нет.</p>}
      <ol className={styles.list}>{history.rows.map((row,i)=><li className={styles.item} key={i}>
        <strong>{row.action}</strong><p>Участник · {row.subject}</p>
        <small>{row.created_at.toISOString().slice(0,16).replace("T"," ")} UTC · {row.actor==="preview" ? "Владелец в Yleum" : "MAX ID "+row.actor}</small>
      </li>)}</ol>
    </Editor>
    <ul className={styles.list}>{members.rows.slice(0, size).map(member => <li className={styles.item} key={member.max_user_id + member.membership + member.version + member.limits.join(",")}>
      <h3>{member.display_name || `MAX ID ${member.max_user_id}`}{actor.id === member.max_user_id && " · вы"}</h3>
      <p>{member.position_name && `${member.position_name} · `}{member.role === "admin" ? "Администратор" : "Сотрудник"}</p>
      {member.display_name && <small>MAX ID {member.max_user_id}</small>}
      {member.role === "staff" && installedAreas.length > 0 && <p>
        {installedAreas.filter(key => !member.limits.includes(key)).map(key => areas[key]).join(" · ") || "Рабочие действия пока не разрешены"}
        {catalog && <small> · Остатки настраиваются отдельно</small>}
      </p>}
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
      {member.role==="staff" && installedAreas.length>0 && <Editor label="Права сотрудника" title={member.display_name || "Права сотрудника"}>
        <form action={saveLimits} className={styles.form}>
          <input type="hidden" name="user" value={member.max_user_id}/>
          <input type="hidden" name="membership" value={member.membership}/>
          <input type="hidden" name="previous" value={[...member.limits].sort().join(",")}/>
          <p>Отметьте, что сотрудник может менять в этом приложении. Если снять отметку, рабочий раздел останется доступен для просмотра.</p>
          {installedAreas.map(key=><label key={key} style={{display:"flex",alignItems:"center",gap:12,minHeight:48}}>
            <input type="checkbox" name={key} defaultChecked={!member.limits.includes(key)} style={{width:22,height:22,minHeight:22,flexShrink:0}}/>{areas[key]}
          </label>)}
          <small>{catalog && "Права на остатки настраиваются отдельно в каталоге. "}Возврат через ЮKassa доступен только владельцу в Yleum.</small>
          <button>Сохранить права</button>
        </form>
      </Editor>}
      {actor.id === "preview" && <Editor label="Изменить роль" title={member.display_name || "Изменить роль"}>
        <form className={styles.form} action={updateMember}>
          <input type="hidden" name="user" value={member.max_user_id} />
          <input type="hidden" name="membership" value={member.membership} />
          <input type="hidden" name="previous" value={member.role} />
          <p>MAX ID {member.max_user_id}</p>
          <p>{member.role === "admin"
            ? "Приглашения администратора закроются. Останется просмотр рабочих разделов. Разрешения на действия можно выбрать после смены роли."
            : "Администратор сможет менять настройки и данные, приглашать сотрудников и управлять их доступом."}</p>
          <button type="submit" name="role" value={member.role === "admin" ? "staff" : "admin"}>
            {member.role === "admin" ? "Сделать сотрудником" : "Назначить администратором"}
          </button>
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
