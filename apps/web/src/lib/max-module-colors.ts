import type { ModuleCustomColors } from "./api/max-module-projects";

export function moduleColorLuminance(color: string) {
  return [0.2126, 0.7152, 0.0722].reduce((sum, weight, index) => {
    const channel = parseInt(color.slice(1 + index * 2, 3 + index * 2), 16) / 255;
    return sum + weight * (channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4);
  }, 0);
}

export function isModuleColor(color: unknown): color is string {
  return typeof color === "string" && /^#[\da-f]{6}$/i.test(color);
}

export function readableModuleColors(colors: ModuleCustomColors) {
  const accent = moduleColorLuminance(colors.accent) + 0.05;
  const surface = moduleColorLuminance(colors.surface) + 0.05;
  const ink = moduleColorLuminance("#17201D") + 0.05;
  return 1.05 / accent >= 4.5 && surface / ink >= 4.5;
}

export const moduleColorContrastHint = "Выберите более тёмный цвет кнопок и светлый фон карточек, чтобы текст читался.";
