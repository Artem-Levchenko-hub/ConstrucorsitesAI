import type { PoolClient } from "pg";
import { abandonBusinessAction, admitBusinessAction, clearBusinessAction } from "./business-trial";
import { pool } from "@/lib/db";

// Call after locking the order row so cancellations and settlements serialize.
export async function orderWasCancelled(client: PoolClient, orderId: string): Promise<boolean> {
  const result = await client.query(
    "select 1 from module_order_cancellations where order_id = $1", [orderId],
  );
  return result.rowCount === 1;
}

export async function inProjectTransaction<T>(work: (client: PoolClient) => Promise<T>): Promise<T> {
  const client = await pool.connect();
  let releaseError: Error | undefined;
  let committing = false;
  try {
    await client.query("begin");
    const result = await work(client);
    await admitBusinessAction(client);
    committing = true;
    await client.query("commit");
    return result;
  } catch (error) {
    await client.query("rollback").catch(() => { releaseError = new Error("Project rollback failed"); });
    // A lost COMMIT acknowledgement is not proof of rollback. Retain the receipt
    // in that case; retrying the original intent is idempotent.
    if (!committing && !releaseError) await abandonBusinessAction(client);
    throw error;
  } finally {
    clearBusinessAction(client);
    client.release(releaseError);
  }
}

// A pending proposal freezes both payment paths. The caller already holds
// the order lock, which also serializes accepting or withdrawing the offer.
export async function orderAwaitingSubstitution(client: PoolClient, orderId: string): Promise<boolean> {
  const result = await client.query(
    "select 1 from module_order_substitutions where order_id=$1 and state='pending'", [orderId],
  );
  return Boolean(result.rowCount);
}


// In the same transaction as the state change, supersede only unsent notices.
// A separate consent prevents expanding an existing timed-reminder subscription.
export async function queueStatus(db: Pick<PoolClient,"query">, modules: readonly string[], id:string,
  kind:"offer"|"moved"|"visit_cancelled"|"ready"|"order_cancelled"|"collected"|"retire_visit") {
  if (!modules.includes("reminders")) return;
  // Keep the lock order shared with disabling notifications. A simultaneous
  // opt-out must not turn a successful order or booking into a foreign-key error.
  const enabled = await db.query("select 1 from module_reminder_settings where enabled for share");
  const order=["ready","order_cancelled","collected"].includes(kind);
  const family=order ? ["ready","order_cancelled"] : ["offer","moved","visit_cancelled"];
  const table=order ? "module_orders" : "module_bookings";
  const consent = enabled.rowCount && (await db.query<{customer_id:string}>(
    `select c.customer_id from ${table} s join module_status_consent c using(customer_id)
      where s.id=$1 for share of c`,[id])).rows[0];
  await db.query(`update module_status_events set superseded_at=now()
    where subject_id=$1 and kind=any($2::text[]) and sent_at is null and superseded_at is null`,[id,family]);
  if (!consent || kind==="collected" || kind==="retire_visit") return;
  await db.query("insert into module_status_events(customer_id,subject_id,kind) values($1,$2,$3)",
    [consent.customer_id,id,kind]);
}
