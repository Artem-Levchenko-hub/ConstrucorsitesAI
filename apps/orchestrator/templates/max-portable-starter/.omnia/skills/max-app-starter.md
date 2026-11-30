# MAX forms, API and private records

Use these starter helpers for the repeated work around a custom feature. Keep the field choices, business rules and design in your product files. For the managed catalog, orders, leads and booking requests, start with the existing SDK.

- `maxJsonRead` and `maxJsonWrite` in `src/lib/omnia/app-api.ts` use the verified MAX session and return JSON. Return a saved record when the UI needs it. A handler with no result returns `data: null`. Give the write handler a shared Zod input schema.
- `requestMaxJson` reads from a local `/api/` route. `useMaxSubmit` exposes `pending`, `data` and `error`. The form owns its inputs. Display `error.fields` near the corresponding input.
- `userRecordColumns` supplies the common Drizzle columns. Supply a numbered SQL migration with the matching access policy. The handler's `withDatabase` uses the session's user. Open that transaction for database work and await external services outside it.

## Example. Save a private note

Add this to `src/lib/db/schema.ts` using the already imported `pgTable`, `text` and `uuid`.

```ts
import { userRecordColumns } from "@/lib/db/user-record";

export const notes = pgTable("notes", {
  ...userRecordColumns(),
  operationKey: uuid("operation_key").notNull(),
  title: text("title").notNull(),
});
```

Add a new numbered SQL file under `drizzle/`. Adjust the table name, fields and constraints for your feature.

```sql
CREATE TABLE notes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  max_user_id text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  operation_key uuid NOT NULL,
  title text NOT NULL,
  UNIQUE (max_user_id, operation_key)
);
ALTER TABLE notes ENABLE ROW LEVEL SECURITY;
ALTER TABLE notes FORCE ROW LEVEL SECURITY;
CREATE POLICY notes_owner ON notes
  USING (max_user_id = nullif(current_setting('app.max_user_id', true), ''))
  WITH CHECK (max_user_id = nullif(current_setting('app.max_user_id', true), ''));
```

Use this handler in `src/app/api/notes/route.ts`. Put your input schema in a shared product file when the client also uses it for validation. Return a record for the same key and input, and a conflict for a reused key with different input.

```ts
import { and, desc, eq } from "drizzle-orm";
import { z } from "zod";
import { notes } from "@/lib/db/schema";
import { maxJsonRead, maxJsonWrite } from "@/lib/omnia/app-api";
import { ManagementError } from "@/lib/omnia/management-resources";

const noteInput = z.object({ title: z.string().trim().min(1, "Введите название").max(120) });
const result = { id: notes.id, title: notes.title };

export const GET = maxJsonRead((_query, context) => context.withDatabase(tx =>
  tx.select(result).from(notes).where(eq(notes.maxUserId, context.userId))
    .orderBy(desc(notes.createdAt), desc(notes.id)).limit(30),
));

export const POST = maxJsonWrite(noteInput, (input, context) => context.withDatabase(async tx => {
  const [saved] = await tx.insert(notes).values({
    ...input, maxUserId: context.userId, operationKey: context.operationKey,
  }).onConflictDoNothing({ target: [notes.maxUserId, notes.operationKey] }).returning(result);
  if (saved) return saved;

  const [previous] = await tx.select(result).from(notes).where(and(
    eq(notes.maxUserId, context.userId), eq(notes.operationKey, context.operationKey),
  )).limit(1);
  if (!previous || previous.title !== input.title) throw new ManagementError("conflict", 409);
  return previous;
}));
```

In your client component, use `const form = useMaxSubmit<{ id: string; title: string }>()`. On submit, call `form.submit("/api/notes", { title })`. Disable the submit button while `form.pending`, render `form.error?.fields.title?.[0]` or `form.error?.message`, and display the saved `form.data`.

If the outcome is unknown after a network or server error, offer an explicit «Повторить отправку» action that calls `form.retry()`. It resends the previous input with the same key while the form is open. Each `form.submit` starts a new operation. The database constraint makes a retry idempotent. Use the confirmed result when updating the UI.
