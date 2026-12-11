"use client";

import { createContext, type ReactNode } from "react";
import type { VisualFormStep } from "./interface-visual";

export const FormDesignContext = createContext<VisualFormStep[] | null>(null);

export function FormDesignProvider({ steps, children }: { steps: VisualFormStep[] | null; children: ReactNode }) {
  return <FormDesignContext.Provider value={steps}>{children}</FormDesignContext.Provider>;
}
