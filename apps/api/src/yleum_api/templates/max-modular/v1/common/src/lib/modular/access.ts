import type { PoolClient } from "pg";
import type { ModuleActor } from "./actor";

export type DB = Pick<PoolClient, "query">;
export const areas = {
  booking: "Предлагать перенос и завершать свои записи",
  orders: "Обрабатывать заказы",
  payments: "Отмечать оплату вручную",
  resources: "Отмечать выдачу и приём в аренде",
  requests: "Обрабатывать заявки",
} as const;
export type Area = keyof typeof areas;

export function installedAreas(enabled: readonly string[]) {
  return (Object.keys(areas) as Area[]).filter(
    (key) => enabled.includes(key) || (key === "orders" && enabled.includes("cart")),
  );
}

export async function lockTeam(db: DB) {
  await db.query("select pg_advisory_xact_lock(hashtextextended(current_schema() || ':module-team',0))");
}

// A changed membership must not leave the member's old invitations actionable.
export async function closeTeamInvites(db: DB, id: string) {
  await db.query(
    "update module_team_invites set closed_at=now() where (issuer=$1 or applicant=$1) and closed_at is null",
    [id],
  );
}

// Check the current membership under the same lock used to change access.
// Existing customer and administrator policies remain with each caller.
export async function staffCanWrite(db: DB, actor: ModuleActor, area: Area) {
  if (actor.role !== "staff") return true;
  const member = await db.query("select 1 from module_team where max_user_id=$1 and role='staff' for share", [
    actor.id,
  ]);
  if (!member.rowCount) return false;
  const denied = await db.query("select 1 from module_staff_limits where max_user_id=$1 and area=$2", [
    actor.id,
    area,
  ]);
  return !denied.rowCount;
}

export async function lockAdmin(db: DB, actor: ModuleActor) {
  if (actor.role !== "admin") return false;
  if (actor.id === "preview") return true;
  return Boolean(
    (await db.query("select 1 from module_team where max_user_id=$1 and role='admin' for share", [actor.id]))
      .rowCount,
  );
}

export async function logTeam(db: DB, actor: ModuleActor, subject: string, action: string) {
  await db.query("insert into module_team_log(actor,subject,action) values($1,$2,$3)", [
    actor.id,
    subject,
    action,
  ]);
}
