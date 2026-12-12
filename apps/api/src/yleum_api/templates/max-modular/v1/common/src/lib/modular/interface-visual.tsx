import type { ReactNode } from "react";
import styles from "./interface-visual.module.css";

export type VisualArtwork = {
  background: string;
  shapes: Array<
    | { kind: "rect"; x: number; y: number; width: number; height: number; radius?: number; color: string }
    | { kind: "circle"; x: number; y: number; radius: number; color: string }
    | { kind: "line"; points: [number, number][]; width: number; color: string }
  >;
};

export type VisualCard<Section extends string> = {
  section: Section;
  title: string;
  description?: string | null;
  tone?: "plain" | "accent";
};

export type VisualFormStep = { title: string; description?: string | null; fields: number };
export type HomeBlock = "intro" | "artwork" | "cards" | "sections";
export type VisualStyle = "editorial" | "gallery" | "poster";

export function hasVisualHome(design?: {
  home_blocks?: HomeBlock[] | null; home_artwork?: VisualArtwork | null; home_cards?: readonly unknown[] | null;
}) {
  return Boolean(design?.home_blocks?.length || design?.home_artwork || design?.home_cards?.length);
}

export function orderedHomeBlocks(order?: HomeBlock[] | null) {
  const fallback: HomeBlock[] = ["intro", "artwork", "cards", "sections"];
  return [...new Set([...(order ?? []), ...fallback])];
}

export function Artwork({ art }: { art: VisualArtwork }) {
  return <svg aria-hidden="true" focusable="false" viewBox="0 0 320 160"
    className={styles.artwork} style={{ backgroundColor: art.background }}>
    {art.shapes.map((shape, index) => {
      switch (shape.kind) {
        case "rect":
          return <rect key={index} x={shape.x} y={shape.y} width={shape.width}
            height={shape.height} rx={shape.radius} fill={shape.color} />;
        case "circle":
          return <circle key={index} cx={shape.x} cy={shape.y} r={shape.radius} fill={shape.color} />;
        case "line":
          return <polyline key={index} points={shape.points.map(point => point.join(",")).join(" ")}
            stroke={shape.color} strokeWidth={shape.width} strokeLinecap="round" strokeLinejoin="round" fill="none" />;
      }
    })}
  </svg>;
}

export function VisualCards<Section extends string>({ cards, render }: {
  cards: readonly VisualCard<Section>[]; render: (card: VisualCard<Section>, content: ReactNode) => ReactNode;
}) {
  if (!cards.length) return null;
  return <ul className={styles.cards}>{cards.map(card => <li key={card.section} data-tone={card.tone ?? "plain"}>
    {render(card, <><strong>{card.title}</strong>{card.description && <span>{card.description}</span>}</>)}
  </li>)}</ul>;
}

export function formPages<T extends { id: string }>(
  fields: T[], visible: T[], plan?: VisualFormStep[] | null,
): Array<{ fields: T[]; title?: string; description?: string | null }> {
  if (!plan?.length) {
    return Array.from({ length: Math.max(1, Math.ceil(visible.length / 3)) }, (_, index) =>
      ({ fields: visible.slice(index * 3, index * 3 + 3) }));
  }
  const allowed = new Set(visible.map(field => field.id));
  let offset = 0;
  const pages = plan.flatMap(({ fields: size, title, description }, index) => {
    // The last step takes any new fields added to the form after the design.
    const end = index === plan.length - 1 ? fields.length : offset + size;
    const group = fields.slice(offset, end).filter(field => allowed.has(field.id));
    offset = end;
    return group.length ? [{ title, description, fields: group }] : [];
  });
  return pages.length ? pages : [{ fields: [] }];
}
