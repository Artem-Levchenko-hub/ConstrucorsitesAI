import { expect, it } from "vitest";
import { moduleLink, moduleSteps } from "@/lib/max-module-navigation";
import { studioHref } from "./StudioProjectLink";

const id = "12345678-abcd-4abc-bbbb-123456789abc";
const target = "/max/studio/project/" + id;

it("preserves all module steps, sections and anchors inside Studio", () => {
  for (const [key] of moduleSteps) {
    expect(studioHref(moduleLink(id, key, "interface") + "#preview"))
      .toBe(target + "?view=" + key + "&section=interface#preview");
  }
  expect(studioHref("/max/modules?draft=ABC")).toBe("/max/studio/create?draft=ABC");
  expect(studioHref("/max")).toBe("/max/studio");
});

it("preserves project tools and leaves unrelated routes alone", () => {
  for (const path of ["", "/manage", "/catalog", "/settings?tab=app", "/integrations?tab=services", "/publish", "/preview", "/dashboard"]) {
    expect(studioHref("/max/" + id + path)).toBe(target + path);
  }
  for (const link of [target, "/max/guide", "/billing", "/api/max/" + id, "https://example.org/max/" + id]) {
    expect(studioHref(link)).toBe(link);
  }
});
