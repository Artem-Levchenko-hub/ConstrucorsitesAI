"use client";

import { useEffect, useState } from "react";
import { inspectFrame } from "./inspect-frame";
import { MaxModulePreview } from "@/components/max/MaxModulePreview";
import styles from "@/components/max/max-module-composer.module.css";
import type {
  InterfaceRole, InterfaceSection, ModuleAppearanceCatalog, ModuleCatalogPage, ModuleInterfaceDesign, ModuleTheme,
} from "@/lib/api/max-module-projects";
import { compileComposition, type ComposerSelection } from "@/lib/max-composer";
import { previewProducts } from "@/components/max/use-module-preview-catalog";

type Frame = {
  id: string; name: string; composition: ComposerSelection; design: ModuleInterfaceDesign;
  role: InterfaceRole; section: InterfaceSection | "home"; theme?: ModuleTheme;
  appearanceCatalog?: ModuleAppearanceCatalog; catalog?: ModuleCatalogPage;
};

export function DesignCheck() {
  const [frame, setFrame] = useState<Frame>();
  useEffect(() => {
    const receive = (event: Event) => setFrame((event as CustomEvent<Frame>).detail);
    window.addEventListener("yleum:measure", receive);
    const bridge = window as Window & { inspectDesignFrame?: typeof inspectFrame };
    bridge.inspectDesignFrame = inspectFrame;
    document.documentElement.dataset.designCheck = "ready";
    return () => {
      window.removeEventListener("yleum:measure", receive);
      delete bridge.inspectDesignFrame;
      delete document.documentElement.dataset.designCheck;
    };
  }, []);
  if (!frame) return null;
  const { id, composition, design, role, section, name, theme, appearanceCatalog } = frame;
  const catalog = frame.catalog;
  return <main key={id} data-measure-id={id} data-max-studio=""
    className={`max-studio-workspace ${styles.workspace} ${styles.measurePreview}`}>
    <MaxModulePreview preset={composition.preset} composition={compileComposition(composition)}
      projectName={name} layout="draft" projectData phoneDevice="iphone-15-pro"
      theme={theme} appearanceCatalog={appearanceCatalog} design={design}
      catalog={catalog && {
        items: previewProducts(catalog), pending: false, failed: false, retry: () => {},
        more: catalog.next_cursor ? () => {} : undefined,
      }}
      review={{ title: name, role, measure: section }} />
  </main>;
}
