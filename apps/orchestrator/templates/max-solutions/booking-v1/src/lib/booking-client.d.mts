export function bookingRequest<T>(
  request: typeof fetch,
  actor: string,
  operation: string,
  payload?: Record<string, string>,
  signal?: AbortSignal,
): Promise<T>;
