import type { PoolClient } from "pg";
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
  try {
    await client.query("begin");
    const result = await work(client);
    await client.query("commit");
    return result;
  } catch (error) {
    await client.query("rollback").catch(() => { releaseError = new Error("Project rollback failed"); });
    throw error;
  } finally {
    client.release(releaseError);
  }
}
