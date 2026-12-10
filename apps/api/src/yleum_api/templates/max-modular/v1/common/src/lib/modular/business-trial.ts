import { createHash, createHmac, randomUUID } from "node:crypto";
import type { PoolClient } from "pg";

type Channel = "cart" | "booking" | "resources";
type NewAction = { customer: string; section: Channel; receipt: string; attempt: string; sent: boolean };
const pending = new WeakMap<object, NewAction>();

// Only successful new inserts register an action. Applying changes to an
// existing order or moving an appointment never enters this path.
export function newBusinessAction(db: object, customer: string, section: Channel, identity: string) {
  if (!process.env.OMNIA_PUBLIC_APP_ORIGIN) return; // Isolated project preview.
  if (pending.has(db)) throw new Error("Unexpected second business action");
  const receipt = createHash("sha256").update(JSON.stringify([section, customer, identity])).digest("hex");
  pending.set(db, { customer, section, receipt, attempt: randomUUID(), sent: false });
}

export function clearBusinessAction(db: object) { pending.delete(db); }

async function admission({ customer, receipt, attempt }: NewAction, action: "admit" | "abandon") {
  const project = process.env.OMNIA_PROJECT_ID;
  const relay = process.env.YLEUM_BUSINESS_ANALYTICS_RELAY;
  const key = process.env.YLEUM_BUSINESS_ANALYTICS_KEY;
  if (!project || !relay || !key || !/^[a-f0-9]{64}$/.test(key) || !/^[1-9]\d{0,19}$/.test(customer)) return 503;
  const path = `/api/runtime/projects/${project}/business-admission`;
  const body = JSON.stringify({ action, receipt, attempt });
  const iat = Math.floor(Date.now() / 1000);
  const claims = Buffer.from(JSON.stringify({ project_id: project, max_user_id: customer,
    method: "POST", path, iat, exp: iat + 60, body_sha256: createHash("sha256").update(body).digest("hex"),
  })).toString("base64url");
  const signed = `v1.${claims}`;
  const assertion = signed + "." + createHmac("sha256", Buffer.from(key, "hex")).update(signed).digest("hex");
  try {
    const url = new URL("/__yleum/business-admission", relay);
    const response = await fetch(url, { method: "POST", redirect: "error", cache: "no-store",
      signal: AbortSignal.timeout(4500), body,
      headers: { "Content-Type": "application/json", "X-Yleum-Business-Assertion": assertion } });
    return response.status;
  } catch { return 503; }
}

export async function admitBusinessAction(db: PoolClient) {
  const action = pending.get(db);
  if (!action) return;
  action.sent = true;
  let status = await admission(action, "admit");
  // Unknown acknowledgements retry the same receipt and attempt.
  if (status >= 500) status = await admission(action, "admit");
  if (status === 204) return;
  if (status < 500) action.sent = false;
  if (status === 200) return;
  // A server-action redirect is thrown. The transaction wrapper rolls back
  // before Next routes the customer back to their unchanged cart or calendar.
  const { redirect } = await import("next/navigation");
  redirect(`/?section=${action.section}&admission=${status === 402 ? "closed" : "unavailable"}`);
}

export async function abandonBusinessAction(db: PoolClient) {
  const action = pending.get(db);
  if (action?.sent) await admission(action, "abandon");
}
