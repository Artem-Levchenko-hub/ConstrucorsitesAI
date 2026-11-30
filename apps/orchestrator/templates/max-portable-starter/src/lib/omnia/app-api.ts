import type { MaxUserTx } from "@/lib/db/index";
import { getMaxUser } from "@/lib/max/session";
import {
  ManagementError,
  managementResponse,
  object,
  parseManagementBody,
  readManagementBody,
  uuid,
} from "@/lib/omnia/management-resources";

type MaxActionContext = {
  userId: string;
  withDatabase: <T>(work: (tx: MaxUserTx) => Promise<T>) => Promise<T>;
};

type MaxWriteContext = MaxActionContext & { operationKey: string };
type InputSchema<T> = {
  safeParse: (value: unknown) =>
    | { success: true; data: T }
    | { success: false; error: { flatten(): { fieldErrors: Record<string, string[] | undefined> } } };
};

function json(body: unknown, status = 200): Response {
  return Response.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

function withSession(handler: (request: Request, context: MaxActionContext) => Promise<Response>) {
  return async (request: Request): Promise<Response> => {
    try {
      const user = await getMaxUser();
      if (!user?.id.trim() || user.id.length > 128 || /[\u0000-\u001f\u007f]/.test(user.id)) {
        throw new ManagementError("unauthorized", 401);
      }
      const expectedActor = request.headers.get("X-Max-Expected-Actor");
      if (expectedActor !== null && expectedActor !== user.id) {
        throw new ManagementError("actor_changed", 409);
      }
      const userId = user.id;
      return await handler(request, {
        userId,
        async withDatabase(work) {
          const { withMaxUser } = await import("@/lib/db/index");
          return withMaxUser(userId, work);
        },
      });
    } catch (error) {
      return managementResponse(error);
    }
  };
}

export function maxJsonRead<Output>(
  read: (query: URLSearchParams, context: MaxActionContext) => Promise<Output>,
) {
  return withSession(async (request, context) => {
    return json({ data: (await read(new URL(request.url).searchParams, context)) ?? null });
  });
}

export function maxJsonWrite<Input, Output>(
  schema: InputSchema<Input>,
  write: (data: Input, context: MaxWriteContext) => Promise<Output>,
) {
  return withSession(async (request, context) => {
    const contentType = request.headers.get("Content-Type")?.split(";")[0]?.trim().toLowerCase();
    if (contentType !== "application/json") {
      throw new ManagementError("invalid_request", 415);
    }
    const body = object(parseManagementBody(await readManagementBody(request)), ["operationKey", "data"]);
    const operationKey = uuid(body.operationKey);
    if (!Object.hasOwn(body, "data")) throw new ManagementError("invalid_request");
    const input = schema.safeParse(body.data);
    if (!input.success) {
      return json({
        error: { code: "invalid_fields", message: "Проверьте поля", fields: input.error.flatten().fieldErrors },
      }, 422);
    }
    return json({ data: (await write(input.data, { ...context, operationKey })) ?? null });
  });
}
