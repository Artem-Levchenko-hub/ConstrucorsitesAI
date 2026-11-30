import { text, timestamp, uuid } from "drizzle-orm/pg-core";

/** Common columns for a project-owned table. Add its matching SQL migration. */
export function userRecordColumns() {
  return {
    id: uuid("id").defaultRandom().primaryKey(),
    maxUserId: text("max_user_id").notNull(),
    createdAt: timestamp("created_at", { withTimezone: true }).defaultNow().notNull(),
    updatedAt: timestamp("updated_at", { withTimezone: true }).defaultNow().notNull(),
  };
}
