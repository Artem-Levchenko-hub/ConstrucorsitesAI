import type { ComponentType } from "react";
import { pool } from "@/lib/db";
import { getMaxUser } from "@/lib/max/session";

type Role = "customer" | "staff" | "admin";
export type ModuleActor = { id: string; role: Role };

export type ModuleViewProps = {
  actor: ModuleActor;
  query: Record<string, string | string[] | undefined>;
};

export type ModuleTransactionProps = { actor: string; kind: "order" | "booking"; subject: string; paidOnline?: boolean; expectedAmount?: string; pendingIntent?: string | null };
export type ModuleTransactionControl = ComponentType<ModuleTransactionProps>;

export async function resolveModuleActor(): Promise<ModuleActor | null> {
  const signedUser = await getMaxUser();
  if (!signedUser) return null;
  // The trusted Project Cell boundary only accepts numeric MAX IDs on public
  // origins. Its private owner bootstrap supplies the synthetic preview actor.
  if (signedUser.id === "preview") return { id: signedUser.id, role: "admin" };

  const result = await pool.query<{ role: "staff" | "admin" }>(
    "select role from module_team where max_user_id = $1",
    [signedUser.id],
  );
  return { id: signedUser.id, role: result.rows[0]?.role ?? "customer" };
}

export async function requireModuleAdmin(): Promise<ModuleActor> {
  const actor = await resolveModuleActor();
  if (actor?.role !== "admin") throw new Error("Управление доступно администратору приложения");
  return actor;
}
