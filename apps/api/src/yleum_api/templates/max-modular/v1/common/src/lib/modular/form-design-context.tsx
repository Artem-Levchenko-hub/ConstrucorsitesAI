"use client";

import { createContext, type ReactNode } from "react";
import type { FieldOrder, FormBlock, VisualFormStep } from "./interface-visual";

export const FormDesignContext = createContext<VisualFormStep[] | null>(null);
type FormOrder = { blocks?: readonly FormBlock[] | null; fields?: FieldOrder | null };
export const FormOrderContext = createContext<FormOrder | null>(null);

export function FormDesignProvider({ steps, order = null, children }: {
  steps: VisualFormStep[] | null; order?: FormOrder | null; children: ReactNode;
}) {
  return <FormDesignContext.Provider value={steps}>
    <FormOrderContext.Provider value={order}>{children}</FormOrderContext.Provider>
  </FormDesignContext.Provider>;
}
