import { createHmac } from "node:crypto";
import { z } from "zod";
import type { OwnerIdentity } from "@/lib/omnia/management-auth";
import { HASH } from "@/lib/omnia/management-resources";
import { closeTeamInvites, lockTeam, logTeam, type DB } from "../access";
import { inProjectTransaction } from "../transaction";
import { adminLinkStatus } from "./store";

const listOp = "module-admin-access-list";
const revokeOp = "module-admin-access-revoke";
const reference = z.string().regex(HASH);
const request = z.discriminatedUnion("op", [
  z.object({op: z.literal(listOp), cursor: reference.nullable()}).strict(),
  z.object({op: z.literal(revokeOp), reference, operation_id: z.string().uuid()}).strict(),
]);
const pageSize = 25;
const headers = { "Cache-Control": "no-store" };
type Membership = { max_user_id: string; epoch: string; display_name: string | null };
type Code = "invalid_request" | "revision_conflict" | "operation_conflict";
const fail = (code: Code) => Response.json({ error: {
  code, message: code === "invalid_request" ? "Некорректный запрос." : "Обновите список администраторов.",
}}, {status: code === "invalid_request" ? 400 : 409, headers});

function referenceKey(identity: OwnerIdentity) {
  const master = process.env.YLEUM_OWNER_ASSERTION_KEY;
  if (!master || !HASH.test(master)) throw Error("Owner management is unavailable");
  return createHmac("sha256", Buffer.from(master, "hex"))
    .update(JSON.stringify(["module-admin-grant-v1", identity.project_id, identity.owner_id, identity.publication_id])).digest();
}

function grantRef(key: Buffer, member: Pick<Membership, "max_user_id" | "epoch">) {
  // Keep the entire PostgreSQL timestamp. JS Date would discard grant microseconds.
  return createHmac("sha256", key).update(JSON.stringify([member.max_user_id, member.epoch])).digest("hex");
}

const members = (db: DB, after: string, limit: number) => db.query<Membership>(`
  select m.max_user_id, extract(epoch from m.granted_at)::text as epoch, p.display_name
  from module_team m left join module_team_profiles p using(max_user_id)
  where m.role='admin' and m.max_user_id > $1 order by m.max_user_id limit $2`, [after, limit]);

async function findGrant(db: DB, key: Buffer, ref: string): Promise<Membership | null> {
  // Only a project's administrators are considered; no customer/employee rows or
  // credentials leave the app. Bound every read even for unusually large teams.
  let after = "";
  for (;;) {
    const { rows } = await members(db, after, 128);
    const match = rows.find(row => grantRef(key, row) === ref);
    if (match || rows.length < 128) return match ?? null;
    after = rows[rows.length - 1].max_user_id;
  }
}

async function list(identity: OwnerIdentity, cursor: string | null) {
  const key = referenceKey(identity);
  return inProjectTransaction(async db => {
    const anchor = cursor && await findGrant(db, key, cursor);
    if (cursor && !anchor) return fail("revision_conflict");
    const { rows } = await members(db, anchor ? anchor.max_user_id : "", pageSize + 1);
    const admins = rows.slice(0, pageSize).map(row => {
      const id = row.max_user_id;
      const suffix = /^[1-9][0-9]+$/.test(id) ? id.slice(-Math.min(id.length - 1, 4)) : "";
      const label = row.display_name?.replace(/[\x00-\x1f\x7f-\x9f]/g, "").trim();
      return { reference: grantRef(key, row), id_suffix: suffix,
        display_name: label && !label.includes(id) ? Array.from(label).slice(0, 64).join("") : null };
    });
    return Response.json({ admins, next_cursor: rows.length > pageSize ? admins[pageSize - 1].reference : null }, { headers });
  });
}

async function revoke(identity: OwnerIdentity, ref: string, operation: string) {
  const key = referenceKey(identity);
  const binding = [identity.project_id, identity.owner_id, identity.publication_id];
  return inProjectTransaction(async db => {
    await lockTeam(db);
    const prior = (await db.query<{same: boolean}>(`select
      reference=$2 and project_id=$3 and owner_id=$4 and publication_id=$5 as same
      from module_admin_revocations where operation_id=$1`, [operation, ref, ...binding])).rows[0];
    if (prior) return prior.same ? Response.json(await adminLinkStatus(db), { headers }) : fail("operation_conflict");
    const grant = await findGrant(db, key, ref);
    if (!grant) return fail("revision_conflict");
    // Removing only this exact admin membership also clears its FK-bound profile
    // and privileges. No appointment, order or other business record is changed.
    const removed = await db.query(`delete from module_team where max_user_id=$1 and role='admin'
      and extract(epoch from granted_at)=$2::numeric`, [grant.max_user_id, grant.epoch]);
    if (!removed.rowCount) return fail("revision_conflict");
    await closeTeamInvites(db, grant.max_user_id);
    await logTeam(db, {id:"yleum-owner",role:"admin"}, grant.max_user_id, "Владелец отозвал доступ администратора через кабинет Yleum");
    await db.query(`insert into module_admin_revocations(operation_id,reference,project_id,owner_id,publication_id)
      values ($1,$2,$3,$4,$5)`, [operation, ref, ...binding]);
    return Response.json(await adminLinkStatus(db), { headers });
  });
}

export async function handleModuleAdminAccess(raw: unknown, identity: OwnerIdentity) {
  if (!raw || typeof raw !== "object" || !("op" in raw) || (raw.op !== listOp && raw.op !== revokeOp)) return null;
  const value = request.safeParse(raw);
  if (!value.success) return fail("invalid_request");
  const data = value.data;
  return data.op === listOp ? list(identity, data.cursor) : revoke(identity, data.reference, data.operation_id);
}
