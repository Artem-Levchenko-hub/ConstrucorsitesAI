import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const livePreview = readFileSync(
  resolve(process.cwd(), "src/components/max/MaxLivePreview.tsx"),
  "utf8",
);
const workspaceShell = readFileSync(
  resolve(process.cwd(), "src/components/max/MaxWorkspaceShell.tsx"),
  "utf8",
);
const editorStyles = readFileSync(resolve(process.cwd(), "src/components/max/max-editor.css"), "utf8");
const editorLayout = readFileSync(resolve(process.cwd(), "src/components/max/MaxEditorLayout.tsx"), "utf8");
const phoneFrameStyles = readFileSync(resolve(process.cwd(), "src/components/max/max-phone-frame.module.css"), "utf8");

describe("MAX live preview surface", () => {
  it("keeps the phone on a transparent stage without a grey framing card", () => {
    expect(livePreview).toMatch(/<aside\s+className="[^"]*\bbg-transparent\b/);
    expect(livePreview).not.toContain('bg-[#f5f3ee]');
    expect(livePreview).not.toContain("0_30px_80px");
    expect(livePreview).toMatch(/<MaxPhoneFrame\s+className="max-preview-device-frame\b/);
    expect(phoneFrameStyles).not.toContain("0 30px 80px");
    expect(phoneFrameStyles).toMatch(/box-shadow:\s*0 12px 28px/);
  });

  it("separates the preview with a white workspace, not an extra rounded card", () => {
    expect(editorLayout).toContain('className="max-editor-desktop-preview"');
    expect(editorStyles).toContain(".max-editor-desktop-preview { min-height: 0; overflow: hidden; border-left: 1px solid #e3e0dc; background: #fff; }");
    expect(editorStyles).toContain("[data-max-editor]");
  });

  it("preserves white generated-app canvases inside the dark product chrome", () => {
    expect(livePreview).toContain(
      'className="max-preview-app-screen relative bg-white" style={{ width: SCREEN_WIDTH, height: SCREEN_HEIGHT }}',
    );
    expect(livePreview).toContain(
      'className="absolute inset-0 size-full border-0 bg-white"',
    );
  });

  it("keeps internal stage costs out of the customer editor", () => {
    expect(workspaceShell).not.toContain("MaxUsageBreakdown");
  });
});
