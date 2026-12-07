import { describe, expect, it } from "vitest";
import { compileComposition, composerRoles, presets, restoreComposition, selectionForPreset } from "../max-composer";

describe("MAX module composition", () => {
  it("includes transitive prerequisites and removes them when the requiring module is deselected", () => {
    const withHistory = compileComposition({ preset: "retail", modules: ["orders"], integrations: [] });
    expect(withHistory.selectedModules.map(module => module.id)).toEqual(["catalog", "cart", "orders"]);
    expect([...withHistory.requiredBy.keys()].sort()).toEqual(["cart", "catalog"]);
    expect(compileComposition({ preset: "retail", modules: [], integrations: [] }).selectedModules).toEqual([]);
  });

  it("activates integration dependencies and detects a missing payment flow", () => {
    const paymentOnly = compileComposition({ preset: "cafe", modules: [], integrations: ["yookassa"] });
    expect(paymentOnly.requiredBy.get("payments")?.has("ЮKassa")).toBe(true);
    expect(paymentOnly.warnings).toHaveLength(1);
    const importOnly = compileComposition({ preset: "cafe", modules: [], integrations: ["iiko"] });
    expect(importOnly.selectedModules.map(module => module.id)).toEqual(["catalog"]);
    const valid = compileComposition({ preset: "cafe", modules: ["cart"], integrations: ["iiko", "yookassa"] });
    expect(valid.selectedModules.map(module => module.id)).toEqual(["catalog", "cart", "payments"]);
    expect(valid.warnings).toEqual([]);
  });

  it("has an applicable view for each role in every preset", () => {
    for (const preset of presets) {
      const { selectedModules, warnings } = compileComposition(selectionForPreset(preset));
      expect(warnings).toEqual([]);
      for (const definition of selectedModules) {
        expect(composerRoles.every(role => Boolean(definition.views[role]))).toBe(true);
      }
    }
  });

  it("allows YooKassa for saved estimates submitted as requests", () => {
    const modules = ["forms", "calculator", "requests", "documents"] as const;
    const estimate = compileComposition({ preset: "beauty", modules: [...modules], integrations: ["yookassa"] });
    expect(estimate.warnings).toEqual([]);
    expect(estimate.selectedModules.map(module => module.id)).toEqual(["payments", ...modules]);
    const unsentEstimate = compileComposition({ preset: "beauty", modules: ["calculator"], integrations: ["yookassa"] });
    expect(unsentEstimate.warnings).toHaveLength(1);
  });

  it("sanitizes a saved configuration and discards malformed storage", () => {
    expect(restoreComposition('{"preset":"beauty","modules":["booking","booking","unknown"],"integrations":["bad"]}'))
      .toEqual({ preset: "beauty", modules: ["booking"], integrations: [] });
    expect(restoreComposition("[broken")).toBeNull();
    expect(restoreComposition('{"preset":"retail","modules":"catalog"}')).toBeNull();
  });
});
