import type { CSSProperties, ReactNode } from "react";
import styles from "./interface-visual.module.css";

export type VisualArtwork = {
  background: string;
  shapes: Array<
    | { kind: "rect"; x: number; y: number; width: number; height: number; radius?: number; color: string }
    | { kind: "circle"; x: number; y: number; radius: number; color: string }
    | { kind: "line"; points: [number, number][]; width: number; color: string }
    | { kind: "path"; d: string; color: string }
  >;
};

export type VisualActionArt = {
  shapes: VisualArtwork["shapes"];
  motion?: { rotate: number; rise: number; scale: number; duration_ms: number } | null;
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
  primary_art?: VisualActionArt | null;
}) {
  return Boolean(design?.home_blocks?.length || design?.home_artwork || design?.home_cards?.length || design?.primary_art);
}

export function orderedHomeBlocks(order?: HomeBlock[] | null, sectionsFirst = false) {
  const fallback: HomeBlock[] = sectionsFirst ? ["sections", "intro", "artwork", "cards"] : ["intro", "artwork", "cards", "sections"];
  return [...new Set([...(order ?? []), ...fallback])];
}

function Drawing({ shapes, className, background }: {
  shapes: VisualArtwork["shapes"]; className: string; background?: string;
}) {
  return <svg aria-hidden="true" focusable="false" viewBox="0 0 320 160"
    className={className} style={{ backgroundColor: background }}>
    {shapes.map((shape, index) => {
      switch (shape.kind) {
        case "rect":
          return <rect key={index} x={shape.x} y={shape.y} width={shape.width}
            height={shape.height} rx={shape.radius} fill={shape.color} />;
        case "circle":
          return <circle key={index} cx={shape.x} cy={shape.y} r={shape.radius} fill={shape.color} />;
        case "line":
          return <polyline key={index} points={shape.points.map(point => point.join(",")).join(" ")}
            stroke={shape.color} strokeWidth={shape.width} strokeLinecap="round" strokeLinejoin="round" fill="none" />;
        case "path":
          return <path key={index} d={shape.d} fill={shape.color} />;
      }
    })}
  </svg>;
}

export function Artwork({ art }: { art: VisualArtwork }) {
  return <Drawing shapes={art.shapes} className={styles.artwork} background={art.background} />;
}

function actionMotionStyle({ rotate, rise, scale, duration_ms }: NonNullable<VisualActionArt["motion"]>): CSSProperties {
  // Reserve space around the 2:1 drawing so rotation and lift leave the label clear.
  const angle = Math.abs(rotate) * Math.PI / 180;
  const widthRatio = Math.max(1, scale * (Math.cos(angle) + Math.sin(angle) / 2));
  const heightRatio = Math.max(1, scale * (Math.cos(angle) + 2 * Math.sin(angle)));
  return {
    "--action-turn": `${rotate}deg`,
    "--action-rise": `${rise}px`,
    "--action-scale": scale,
    "--action-duration": `${duration_ms}ms`,
    "--action-width-ratio": widthRatio,
    "--action-aspect": 2 * widthRatio / heightRatio,
    "--action-gap": `${Math.abs(rise)}px`,
  } as CSSProperties;
}

export function ActionArt({ art, label }: { art: VisualActionArt; label: ReactNode }) {
  const { motion } = art;
  return <span className={styles.actionArt} data-action-art="" data-motion={motion ? "" : undefined}
    style={motion ? actionMotionStyle(motion) : undefined}>
    <span className={styles.actionStage}>
      <Drawing shapes={art.shapes} className={styles.actionDrawing} />
    </span>
    <span className={styles.actionLabel}>{label}</span>
  </span>;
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
