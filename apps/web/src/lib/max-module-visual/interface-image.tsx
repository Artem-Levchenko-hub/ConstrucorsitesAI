"use client";

import { useCallback, useState, type ReactNode } from "react";
import styles from "./interface-visual.module.css";

export type VisualImage = { url: string; kind: "photo" | "illustration" | "cutout" };

export function InterfaceImage({ image, className, children }: {
  image: VisualImage; className: string; children: ReactNode;
}) {
  const [status, setStatus] = useState<"pending" | "ready" | "failed">("pending");
  const checkCachedImage = useCallback((node: HTMLImageElement | null) => {
    if (node?.complete) setStatus(node.naturalWidth > 0 ? "ready" : "failed");
  }, []);

  return <span className={`${className} ${styles.imageFrame}`} data-visual-image={image.kind}>
    {status !== "ready" && children}
    {status !== "failed" && (
      // eslint-disable-next-line @next/next/no-img-element -- Use the same public PNG URL in previews and installed apps.
      <img ref={checkCachedImage} className={styles.image} src={image.url} alt=""
        hidden={status !== "ready"} decoding="async" referrerPolicy="no-referrer"
        onLoad={() => setStatus("ready")} onError={() => setStatus("failed")} />
    )}
  </span>;
}
