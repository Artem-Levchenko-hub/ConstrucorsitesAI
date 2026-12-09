import { inflateSync } from "node:zlib";
import { z } from "zod";
import { claimTurn, finishTurn, readTurn, refuseTurn } from "./store";

export const rpcActor = z.string().regex(/^[1-9][0-9]{0,19}$/);
export const packedResult = {
  answer_zlib: z
    .string()
    .min(1)
    .max(32 * 1024)
    .regex(/^[A-Za-z0-9+/]+={0,2}$/),
  model: z.string().min(1).max(120),
};
export function unpackAnswer(encoded: string) {
  try {
    const answer = new TextDecoder("utf-8", { fatal: true }).decode(
      inflateSync(Buffer.from(encoded, "base64"), { maxOutputLength: 96000 }),
    );
    return answer.trim() && Array.from(answer).length <= 24000 ? answer : null;
  } catch {
    return null;
  }
}
export function badRequest() {
  return Response.json(
    { error: { code: "invalid_request", message: "Проверьте параметры запроса" } },
    { status: 400 },
  );
}
const target = { actor: rpcActor, turn: z.string().uuid() };
const requests = z.discriminatedUnion("op", [
  z.object({ ...target, op: z.literal("module-assistant-plan") }).strict(),
  z.object({ ...target, op: z.literal("module-assistant-dispatch"), attempt: z.string().uuid() }).strict(),
  z.object({ ...target, op: z.literal("module-assistant-refused"), attempt: z.string().uuid() }).strict(),
  z.object({ ...target, op: z.literal("module-assistant-complete"), ...packedResult }).strict(),
]);
export async function handleModuleAssistant(raw: unknown): Promise<Response | null> {
  if (
    !raw ||
    typeof raw !== "object" ||
    !("op" in raw) ||
    typeof raw.op !== "string" ||
    !raw.op.startsWith("module-assistant-")
  )
    return null;
  const parsed = requests.safeParse(raw);
  if (!parsed.success) return badRequest();
  const r = parsed.data;
  switch (r.op) {
    case "module-assistant-plan":
      return Response.json(await readTurn(r.actor, r.turn));
    case "module-assistant-dispatch":
      return Response.json(await claimTurn(r.actor, r.turn, r.attempt));
    case "module-assistant-refused":
      return Response.json(await refuseTurn(r.actor, r.turn, r.attempt));
    case "module-assistant-complete": {
      const answer = unpackAnswer(r.answer_zlib);
      return answer ? Response.json(await finishTurn(r.actor, r.turn, answer, r.model)) : badRequest();
    }
  }
}
