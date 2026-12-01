import type { PoolClient } from "pg";
import { pool } from "@/lib/db";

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
