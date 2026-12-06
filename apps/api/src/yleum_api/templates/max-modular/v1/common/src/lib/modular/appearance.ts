import type { CSSProperties } from "react";
import { z } from "zod";
import catalog from "@/lib/modular/appearance-catalog.json";
import preset from "@/lib/modular/theme.json";

const hex = z.string().regex(/^#[0-9a-f]{6}$/i);
const legacyTheme = z.object({
  accent: hex,
  surface: hex,
  radius: z.union([z.literal(4), z.literal(8), z.literal(12), z.literal(16), z.literal(20)]),
  font: z.enum(["system", "sans", "serif"]),
}).strict();

const catalogId = z.string().optional().catch(undefined);
const appearanceTheme = legacyTheme.extend({
  palette_id: catalogId,
  typography_id: catalogId,
  legacy: z.enum(["none", "colors", "font", "both"]).optional(),
});
const legacyPrefix = "module-theme:v1:";
const formats = [
  [legacyPrefix, legacyTheme],
  ["module-theme:v2:", appearanceTheme],
] as const;

type SavedAppearance = z.infer<typeof appearanceTheme>;

function readSavedAppearance(saved: string): SavedAppearance | undefined {
  const format = formats.find(([prefix]) => saved.startsWith(prefix));
  if (!format) return;
  const [prefix, schema] = format;
  try {
    const current = schema.safeParse(JSON.parse(saved.slice(prefix.length)));
    if (current.success) {
      return prefix === legacyPrefix ? { ...current.data, legacy: "both" } : current.data;
    }
  } catch {
    // Invalid saved JSON falls back to the preset.
  }
}

function legacyHeading(font: string) {
  if (font === "sans") return "Arial, sans-serif";
  if (font === "serif") return "Georgia, serif";
  return "system-ui, sans-serif";
}

export function resolveAppearance(saved: string, sheet = false) {
  const settings = readSavedAppearance(saved);
  const legacy = settings?.legacy;
  const accent = settings?.accent ?? preset.accent;
  const surface = settings?.surface ?? preset.surface;
  const font = settings?.font ?? preset.font;
  const keepColors = legacy === "colors" || legacy === "both";
  const keepFont = legacy === "font" || legacy === "both";
  // Older v2 settings carried preset values without saying which fields were explicit.
  const inferLegacy = legacy === undefined;
  const hasLegacyAccent = keepColors || (inferLegacy && accent.toLowerCase() !== preset.accent.toLowerCase());
  const hasLegacySurface = keepColors || (inferLegacy && surface.toLowerCase() !== preset.surface.toLowerCase());
  const hasLegacyFont = keepFont || (inferLegacy && font !== preset.font);
  const defaultAccent = sheet ? "#20362e" : preset.accent;
  const defaultFont = sheet ? "system" : preset.font;
  const palette = catalog.palettes.find(({ id }) => id === settings?.palette_id);
  const typography = catalog.typography.find(({ id }) => id === settings?.typography_id);
  const tokens = palette?.tokens;
  const darkPalette = tokens?.text === "#FFFFFF";

  const style = {
    "--module-accent": tokens?.primary ?? (hasLegacyAccent ? accent : defaultAccent),
    "--module-surface": tokens?.surface ?? (hasLegacySurface ? surface : preset.surface),
    "--module-radius": `${settings?.radius ?? preset.radius}px`,
    "--module-heading": typography?.heading_stack ?? legacyHeading(hasLegacyFont ? font : defaultFont),
    ...(tokens && {
      colorScheme: darkPalette ? "dark" : "light",
      "--module-error": darkPalette ? "#FFB9AD" : "#9C2C2C",
      "--module-on-accent": tokens.on_primary,
      "--module-banner": tokens.banner,
      "--module-on-banner": tokens.on_banner,
      "--ink": tokens.text,
      "--muted": tokens.muted,
      "--line": tokens.border,
      "--paper": tokens.surface,
      "--dock": tokens.surface,
      "--wash": tokens.background,
      "--selection": tokens.selection,
      "--module-on-selection": tokens.on_selection,
    }),
    ...(typography && {
      "--module-body": typography.body_stack,
      "--module-heading-scale": typography.heading_scale,
    }),
  } as CSSProperties;
  return {
    style,
    customColors: Boolean(palette) || hasLegacyAccent || hasLegacySurface,
    customFont: Boolean(typography) || hasLegacyFont,
    paletteId: palette?.id,
    typographyId: typography?.id,
    stylesheet: typography ? catalog.font_stylesheet : undefined,
  };
}
