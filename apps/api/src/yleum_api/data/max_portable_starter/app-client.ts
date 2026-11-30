"use client";

import {
  assertIdentityScope,
  captureIdentityScope,
  IdentityScopeError,
  reportIdentityInvalidation,
  type IdentityScope,
} from "@/lib/omnia/identity-scope";

export class MaxRequestError extends Error {
  constructor(
    public readonly code: string,
    public readonly status: number,
    public readonly fields: Record<string, string[]> = {},
  ) {
    super(code === "invalid_fields" ? "Проверьте поля" : "Не удалось выполнить запрос. Попробуйте ещё раз.");
  }
}

export function asMaxRequestError(error: unknown): MaxRequestError {
  if (error instanceof MaxRequestError) return error;
  if (error instanceof IdentityScopeError) return new MaxRequestError(error.code, error.status);
  return new MaxRequestError("unavailable", 503);
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function errorFields(value: unknown): Record<string, string[]> {
  return Object.fromEntries(Object.entries(record(value)).filter(
    (entry): entry is [string, string[]] =>
      Array.isArray(entry[1]) && entry[1].every((message: unknown) => typeof message === "string"),
  ));
}

type Write = { operationKey: string; data: unknown };

export async function requestMaxJson<Output>(
  path: string,
  write?: Write,
  scope: IdentityScope = captureIdentityScope(),
): Promise<Output> {
  const origin = "https://max.invalid";
  const target = new URL(path, origin);
  if (!path.startsWith("/api/") || target.origin !== origin || !target.pathname.startsWith("/api/") || target.hash) {
    throw new MaxRequestError("invalid_request", 400);
  }

  assertIdentityScope(scope);
  let response: Response;
  try {
    response = await fetch(target.pathname + target.search, {
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      method: write ? "POST" : "GET",
      headers: {
        "X-Max-Expected-Actor": scope.actor,
        ...(write ? { "Content-Type": "application/json" } : {}),
      },
      ...(write ? { body: JSON.stringify(write) } : {}),
    });
  } catch {
    assertIdentityScope(scope);
    throw new MaxRequestError("unavailable", 503);
  }
  assertIdentityScope(scope);
  if (response.status === 401) {
    reportIdentityInvalidation(scope);
    throw new MaxRequestError("unauthorized", 401);
  }

  let body: Record<string, unknown>;
  try {
    body = record(await response.json());
  } catch {
    assertIdentityScope(scope);
    throw new MaxRequestError("unavailable", response.ok ? 503 : response.status);
  }
  assertIdentityScope(scope);
  if (!response.ok) {
    const error = record(body.error);
    const code = typeof error.code === "string" ? error.code : "unavailable";
    if (response.status === 409 && code === "actor_changed") reportIdentityInvalidation(scope);
    throw new MaxRequestError(code, response.status, errorFields(error.fields));
  }
  if (!Object.hasOwn(body, "data")) throw new MaxRequestError("unavailable", 503);
  return body.data as Output;
}
