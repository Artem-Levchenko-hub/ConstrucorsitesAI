"use client";

import { useRef, useState } from "react";
import { asMaxRequestError, MaxRequestError, requestMaxJson } from "./app-client";
import {
  assertIdentityScope,
  captureIdentityScope,
  getIdentitySnapshot,
  IdentityScopeError,
} from "@/lib/omnia/identity-scope";

type SubmitState<T> = {
  pending: boolean;
  data: T | undefined;
  error: MaxRequestError | null;
};

type Intent = { path: string; write: { operationKey: string; data: unknown } };

export function useMaxSubmit<Output>() {
  const [state, setState] = useState<SubmitState<Output>>({ pending: false, data: undefined, error: null });
  // MaxAppProvider remounts the form when the verified principal changes.
  const [generation] = useState(() => getIdentitySnapshot().generation);
  const busy = useRef(false);
  const intent = useRef<Intent | null>(null);

  async function send(prepare: () => Intent): Promise<Output | undefined> {
    if (busy.current) return;
    busy.current = true;
    setState({ pending: true, data: undefined, error: null });
    try {
      const scope = captureIdentityScope();
      if (scope.generation !== generation) throw new IdentityScopeError("actor_changed", 409);
      const request = prepare();
      intent.current = request;
      const saved = await requestMaxJson<Output>(request.path, request.write, scope);
      assertIdentityScope(scope);
      intent.current = null;
      setState({ pending: false, data: saved, error: null });
      return saved;
    } catch (error) {
      setState({ pending: false, data: undefined, error: asMaxRequestError(error) });
    } finally {
      busy.current = false;
    }
  }

  function submit(path: string, data: unknown): Promise<Output | undefined> {
    return send(() => {
      intent.current = null;
      const body = JSON.stringify(data);
      if (body === undefined) throw new MaxRequestError("invalid_request", 400);
      return { path, write: { operationKey: crypto.randomUUID(), data: JSON.parse(body) } };
    });
  }

  async function retry(): Promise<Output | undefined> {
    const previous = intent.current;
    if (previous) return send(() => previous);
  }

  return { ...state, submit, retry };
}
