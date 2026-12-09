"use server";

import { createHash, randomBytes } from "node:crypto";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { requireModuleAdmin, resolveModuleActor } from "./actor";
import { inProjectTransaction } from "./transaction";
import { lockAdmin, logTeam, areas, installedAreas, lockTeam, type DB as TeamDB } from "./access";
import { sectionHref } from "./navigation";
import installed from "./composition.json";

const digest = (token: string) => createHash("sha256").update(token).digest("hex");
const finish = (team: string) => redirect(sectionHref("team", { team }, "module-team"));

export async function invite(_: { message: string; token?: string; link?: string }, form: FormData) {
  const actor = await requireModuleAdmin();
  const label = String(form.get("label") ?? "").trim();
  const bot = String(form.get("bot") ?? "")
    .trim()
    .replace(/^@/, "");
  if (
    !label ||
    label.length > 64 ||
    /[\u0000-\u001f]/.test(label) ||
    (bot && !/^[a-zA-Z0-9_-]{1,80}$/.test(bot))
  ) {
    return { message: "Укажите имя сотрудника и проверьте короткое имя бота." };
  }
  const token = randomBytes(16).toString("hex");
  const issued = await inProjectTransaction(async (db) => {
    if (!(await lockAdmin(db, actor))) return false;
    await db.query(
      "insert into module_team_invites(digest,label,issuer,created_at,expires_at) values($1,$2,$3,clock_timestamp(),clock_timestamp()+interval '24 hours')",
      [digest(token), label, actor.id],
    );
    await logTeam(db, actor, label, "Создано приглашение на сутки");
    return true;
  });
  if (!issued) return { message: "Проверьте права администратора." };
  revalidatePath("/");
  return {
    message: "Передайте приглашение лично. Ссылка и код действуют сутки, скопируйте их сейчас.",
    token,
    link: bot ? "https://max.ru/" + bot + "?startapp=team_" + token : "",
  };
}

export async function applyInvite(_: string, form: FormData) {
  const actor = await resolveModuleActor();
  const token = String(form.get("token") ?? "")
    .trim()
    .toLowerCase()
    .replace(/^team_/, "");
  const invalid = "Код не подходит или уже использован. Попросите новое приглашение.";
  if (
    !actor ||
    actor.role !== "customer" ||
    !/^[1-9]\d{0,18}$/.test(actor.id) ||
    !/^[a-f0-9]{32}$/.test(token)
  )
    return invalid;
  const applied = await inProjectTransaction(async (db) => {
    await lockTeam(db);
    if ((await db.query("select 1 from module_team where max_user_id=$1", [actor.id])).rowCount) return false;
    const candidate = (await db.query("select id from module_team_invites where digest=$1", [digest(token)]))
      .rows[0];
    if (!candidate || !(await activeIssuer(db, candidate.id))) return false;
    const row = await db.query(
      `update module_team_invites set applicant=$1 where digest=$2 and expires_at>clock_timestamp()
      and closed_at is null and applicant is null returning label`,
      [actor.id, digest(token)],
    );
    if (!row.rowCount) return false;
    await logTeam(db, actor, actor.id, "Запрошен доступ сотрудника");
    return true;
  });
  return applied
    ? "Заявка отправлена. После подтверждения администратором откройте приложение заново."
    : invalid;
}

export async function decideInvite(form: FormData) {
  const actor = await requireModuleAdmin();
  const id = String(form.get("invite"));
  const approve = form.get("decision") === "approve";
  if (!/^[a-f0-9-]{36}$/.test(id) || (!approve && form.get("decision") !== "cancel")) return finish("stale");
  const changed = await inProjectTransaction(async (db) => {
    await lockTeam(db);
    if (!(await lockAdmin(db, actor)) || (approve && !(await activeIssuer(db, id)))) return false;
    const invite = (
      await db.query(
        `select label,applicant from module_team_invites
      where id::text=$1 and closed_at is null and expires_at>clock_timestamp() for update`,
        [id],
      )
    ).rows[0];
    if (!invite) return false;
    if (approve) {
      if (!invite.applicant || invite.applicant !== form.get("applicant")) return false;
      const member = await db.query(
        "insert into module_team(max_user_id,role) values($1,'staff') on conflict do nothing",
        [invite.applicant],
      );
      if (!member.rowCount) return false;
      await db.query("insert into module_team_profiles(max_user_id,display_name) values($1,$2)", [
        invite.applicant,
        invite.label,
      ]);
      await startReadOnly(db, invite.applicant);
      await closeInvites(db, invite.applicant);
    }
    if (!approve) await db.query("update module_team_invites set closed_at=now() where id=$1", [id]);
    await logTeam(
      db,
      actor,
      invite.applicant ?? invite.label,
      approve ? "Подтверждён доступ на просмотр" : "Приглашение отозвано",
    );
    return true;
  });
  finish(changed ? (approve ? "joined" : "revoked") : "stale");
}

export async function saveLimits(form: FormData) {
  const actor = await requireModuleAdmin();
  const id = String(form.get("user"));
  const changed = await inProjectTransaction(async (db) => {
    if (!(await lockAdmin(db, actor))) return false;
    const member = await db.query(
      "select 1 from module_team where max_user_id=$1 and role='staff' and granted_at::text=$2 for update",
      [id, form.get("membership")],
    );
    if (!member.rowCount) return false;
    const current = (
      await db.query("select area from module_staff_limits where max_user_id=$1 order by area", [id])
    ).rows
      .map((r) => r.area)
      .sort()
      .join(",");
    if (current !== form.get("previous")) return false;
    const changes: string[] = [];
    for (const area of installedAreas(installed.install_order)) {
      const allow = form.has(area);
      const result = await db.query(
        allow
          ? "delete from module_staff_limits where max_user_id=$1 and area=$2"
          : "insert into module_staff_limits(max_user_id,area) values($1,$2) on conflict do nothing",
        [id, area],
      );
      if (result.rowCount) changes.push((allow ? "Разрешено — " : "Закрыто — ") + areas[area].toLowerCase());
    }
    if (changes.length) await logTeam(db, actor, id, changes.join(". "));
    return true;
  });
  finish(changed ? "updated" : "stale");
}

// Joining, removal and role changes all touch memberships and outstanding invites.
// Serialize these short transitions per project. Module writes still lock just their member row.
async function closeInvites(db: TeamDB, id: string) {
  await db.query(
    "update module_team_invites set closed_at=now() where (issuer=$1 or applicant=$1) and closed_at is null",
    [id],
  );
}

async function startReadOnly(db: TeamDB, id: string) {
  await db.query(
    "insert into module_staff_limits(max_user_id,area) select $1,unnest($2::text[]) on conflict do nothing",
    [id, Object.keys(areas)],
  );
}

async function activeIssuer(db: TeamDB, inviteId: string) {
  // A later grant to the same MAX ID must not revive an earlier link.
  const row = (
    await db.query<{ issuer: string; created_at: string }>(
      "select issuer,created_at::text from module_team_invites where id::text=$1 and closed_at is null",
      [inviteId],
    )
  ).rows[0];
  if (!row) return false;
  if (row.issuer === "preview") return true;
  return Boolean(
    (
      await db.query(
        `select 1 from module_team where max_user_id=$1 and role='admin'
    and granted_at <= $2::timestamptz for share`,
        [row.issuer, row.created_at],
      )
    ).rowCount,
  );
}

export async function updateMember(form: FormData) {
  const actor = await requireModuleAdmin();
  const id = String(form.get("user") ?? "").trim();
  const requested = form.get("role");
  const owner = actor.id === "preview";
  if (!/^[1-9]\d{0,18}$/.test(id) || id === actor.id) return finish("invalid");
  const changed = await inProjectTransaction(async (db) => {
    await lockTeam(db);
    if (!(await lockAdmin(db, actor))) return false;
    const membership = form.get("membership");
    const previous = form.get("previous");
    if (requested === "remove") {
      const result = await db.query(
        `delete from module_team where max_user_id=$1 and ($2 or role='staff')
        and granted_at::text=$3 and role=$4`,
        [id, owner, membership, previous],
      );
      if (!result.rowCount) return false;
      await closeInvites(db, id);
      await logTeam(db, actor, id, "Доступ отозван");
      return true;
    }
    if (requested !== "staff" && !(owner && requested === "admin")) return false;
    // Adding by number can never silently change an existing person's role.
    const updated =
      membership === null && previous === null
        ? await db.query(
            "insert into module_team(max_user_id,role,granted_at) values($1,$2,clock_timestamp()) on conflict do nothing",
            [id, requested],
          )
        : owner &&
          (await db.query(
            `update module_team set role=$2, granted_at=clock_timestamp()
          where max_user_id=$1 and role<>$2 and granted_at::text=$3 and role=$4`,
            [id, requested, membership, previous],
          ));
    if (!updated || !updated.rowCount) return false;
    await closeInvites(db, id);
    if (installed.install_order.some((name) => name === "catalog")) {
      await db.query("delete from module_stock_access where max_user_id=$1", [id]);
    }
    await db.query("delete from module_staff_limits where max_user_id=$1", [id]);
    if (requested === "staff") await startReadOnly(db, id);
    await logTeam(
      db,
      actor,
      id,
      requested === "admin" ? "Назначен администратор" : "Назначен сотрудник с доступом на просмотр",
    );
    return true;
  });
  finish(!changed ? "unchanged" : requested === "staff" ? "joined" : "updated");
}
