"use client";

import { ProductArt } from "@/app/ModuleSheet";
import installed from "../composition.json";
import Image from "next/image";
import { useState } from "react";
import styles from "./commerce.module.css";

export function ProductPhoto({ src, detail = false }: { src: string; detail?: boolean }) {
  const [failed, setFailed] = useState("");
  if (!src.startsWith("https://") || failed === src) return detail || installed.composition.preset === "beauty" ? null : <ProductArt preset={installed.composition.preset} />;
  return <Image unoptimized src={src} alt="" width={detail ? 640 : 112} height={detail ? 400 : 112}
    className={detail ? styles.fullPhoto : styles.photo} referrerPolicy="no-referrer"
    onError={() => setFailed(src)} />;
}
