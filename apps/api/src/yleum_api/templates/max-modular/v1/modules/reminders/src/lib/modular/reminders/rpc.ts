import { z } from "zod";
import composition from "@/lib/modular/composition.json";
import { claimDueReminder, confirmReminder, failed, verifyReminder } from "./store";

const request = z.discriminatedUnion("op", [
  z.object({op:z.literal("module-reminder-check"),claim:z.string().uuid()}).strict(),
  z.object({ op: z.literal("module-reminder-claim"), claim: z.string().uuid() }).strict(),
  z.object({op:z.literal("module-reminder-failure"),claim:z.string().uuid(),reason:z.enum(["token","rejected","unknown","expired"])}).strict(),
  z.object({ op: z.literal("module-reminder-confirm"), claim: z.string().uuid() }).strict(),
]);

export async function handleModuleReminder(raw: unknown): Promise<Response | null> {
  if (!raw || typeof raw !== "object" || !("op" in raw) ||
      (raw.op !== "module-reminder-check" && raw.op !== "module-reminder-claim" && raw.op !== "module-reminder-confirm" && raw.op !== "module-reminder-failure")) return null;
  const headers = { "Cache-Control": "no-store" };
  if (!composition.composition.integrations.includes("max-notifications")) {
    return Response.json({ error: { code: "unsupported", message: "Напоминания недоступны" } }, { status: 409, headers });
  }
  const parsed = request.safeParse(raw);
  if (!parsed.success) {
    return Response.json({ error: { code: "invalid_request", message: "Некорректный запрос" } }, { status: 400, headers });
  }
  const value = parsed.data;
  if(value.op==="module-reminder-failure"){
    return Response.json({recorded:await failed(value.claim,value.reason)},{headers});
  }
  if (value.op === "module-reminder-check") return Response.json({reminder:await verifyReminder(value.claim)},{headers});
  return Response.json(value.op === "module-reminder-claim"
    ? { verify: true, reminder: await claimDueReminder(value.claim) }
    : { confirmed: await confirmReminder(value.claim) }, { headers });
}
