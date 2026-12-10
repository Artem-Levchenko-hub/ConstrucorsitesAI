import { createHash, randomBytes } from "node:crypto";
import { pool } from "@/lib/db";
import type { OwnerIdentity } from "@/lib/omnia/management-auth";
import { UUID } from "@/lib/omnia/management-resources";
import { closeTeamInvites, lockTeam, logTeam, type DB } from "../access";
import { inProjectTransaction } from "../transaction";

export function publishedIdentity(): OwnerIdentity | null {
  const project_id = process.env.YLEUM_OWNER_PROJECT_ID;
  const owner_id = process.env.YLEUM_OWNER_ID;
  const publication_id = process.env.YLEUM_OWNER_PUBLICATION_ID;
  if (!project_id || !owner_id || !publication_id || ![project_id, owner_id, publication_id].every(id => UUID.test(id))) return null;
  return { project_id, owner_id, publication_id };
}

export function linkableMaxId(id: string): boolean {
  return /^[1-9][0-9]{0,18}$/.test(id) && BigInt(id) <= 9223372036854775807n;
}

const digest = (code: string) => createHash("sha256").update(code, "ascii").digest("hex");

export async function issueLinkCode(maxUserId: string): Promise<string | null> {
  const identity = publishedIdentity();
  if (!identity || !linkableMaxId(maxUserId)) return null;
  const code = randomBytes(8).toString("hex");
  await inProjectTransaction(async db => {
    // At most one outstanding code per signed actor. Different users may issue
    // codes concurrently; completed confirmations remain as replay receipts.
    await db.query("select pg_advisory_xact_lock(hashtextextended('admin-link:' || $1::text,0))", [maxUserId]);
    await db.query("delete from module_admin_links where max_user_id=$1 and operation_id is null", [maxUserId]);
    await db.query(`delete from module_admin_links where digest in (
      select digest from module_admin_links where operation_id is null and expires_at<=clock_timestamp()
      order by expires_at limit 32 for update skip locked)`);
    await db.query(`insert into module_admin_links
      (digest,project_id,owner_id,publication_id,max_user_id,expires_at)
      values ($1,$2,$3,$4,$5,clock_timestamp()+interval '10 minutes')`,
      [digest(code), identity.project_id, identity.owner_id, identity.publication_id, maxUserId]);
  });
  return code;
}

export async function adminLinkStatus(db: DB = pool) {
  const { rows } = await db.query<{n: number}>("select count(*)::int as n from module_team where role='admin'");
  return { available: true as const, admin_count: rows[0].n };
}

type LinkError = "invalid_request" | "operation_conflict" | "revision_conflict";
export async function confirmLink(identity: OwnerIdentity, code: string, operation: string):
  Promise<{available: true; admin_count: number} | { error: LinkError }> {
  const hash = digest(code);
  const binding = [identity.project_id, identity.owner_id, identity.publication_id];
  return inProjectTransaction(async db => {
    // Serializes with team grants/revocations, keeping both checking and auditing atomic.
    await lockTeam(db);
    const replay = (await db.query<{same: boolean; still_admin: boolean}>(`
      select (l.digest=$2 and l.project_id=$3 and l.owner_id=$4 and l.publication_id=$5) as same,
        exists(select 1 from module_team m where m.max_user_id=l.max_user_id and m.role='admin'
          and m.granted_at=l.membership_granted_at) as still_admin
      from module_admin_links l where l.operation_id=$1`, [operation, hash, ...binding])).rows[0];
    if (replay) {
      if (!replay.same) return { error: "operation_conflict" };
      return replay.still_admin ? adminLinkStatus(db) : { error: "revision_conflict" };
    }
    const candidate = (await db.query<{max_user_id: string}>(`
      select max_user_id from module_admin_links where digest=$1 and project_id=$2 and owner_id=$3
        and publication_id=$4 and operation_id is null and expires_at>clock_timestamp() for update`,
      [hash, ...binding])).rows[0];
    if (!candidate) return { error: "invalid_request" };
    const user = candidate.max_user_id;
    const member = (await db.query<{role:string}>("select role from module_team where max_user_id=$1 for update", [user])).rows[0];
    // Promotion of an employee with existing access is a separate, deliberate role change.
    if (member && member.role !== "admin") return { error: "revision_conflict" };
    if (!member) {
      await db.query("insert into module_team(max_user_id,role,granted_at) values ($1,'admin',clock_timestamp())", [user]);
      await closeTeamInvites(db, user);
    }
    await db.query(`update module_admin_links set operation_id=$2,
      membership_granted_at=(select granted_at from module_team where max_user_id=$3)
      where digest=$1`, [hash, operation, user]);
    await logTeam(db, {id: "yleum-owner", role: "admin"}, user,
      member ? "Владелец подтвердил действующего администратора" : "Владелец назначил администратора через кабинет Yleum");
    return adminLinkStatus(db);
  });
}
