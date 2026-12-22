import { headers } from "next/headers";
import { pool } from "@/lib/db";
import { linkableMaxId } from "./store";

// Called only after the owner assertion has been verified. The boundary, not
// the browser or the owner, supplies the member of the authenticated MAX session.
export async function desktopLogin(raw: object) {
  const id = (await headers()).get("x-omnia-desktop-member");
  const valid = Object.keys(raw).sort().join() === "code_hash,op,ticket_hash";
  const membership = valid && id && linkableMaxId(id) && (await pool.query<{epoch:string}>(
    "select (extract(epoch from granted_at)*1000000)::bigint::text as epoch from module_team where max_user_id=$1 and role='admin'",
    [id],
  )).rows[0]?.epoch;
  return membership
    ? Response.json({ membership }, {headers: {"Cache-Control":"private, no-store"}})
    : Response.json({ error:{ code:"invalid_request",message:"Проверьте код и права администратора." } },
        {status:400,headers: {"Cache-Control":"no-store"}});
}
