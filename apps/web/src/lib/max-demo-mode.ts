import "server-only";

export function isMaxOpenCodeDemo(): boolean {
  return process.env.MAX_DEMO_OPENCODE === "1";
}
