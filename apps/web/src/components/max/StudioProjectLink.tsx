"use client";

import Link from "next/link";
import { createContext, useContext, type ComponentProps } from "react";

const StudioContext = createContext(false);

export function StudioScope({ children }: { children: React.ReactNode }) {
  return <StudioContext.Provider value={true}>{children}</StudioContext.Provider>;
}

// Leave API, help, billing and external URLs alone.
export function studioHref(path: string) {
  if (path === "/max") return "/max/studio";
  if (/^\/max\/modules(?:[?#]|$)/.test(path)) return path.replace("/max/modules", "/max/studio/create");
  return path.replace(/^\/max\/(?:modules\/)?([0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12})(?=[/?#]|$)/i,
    "/max/studio/project/$1");
}

const unchanged = (href: string) => href;

export function useStudioScope() {
  return useContext(StudioContext);
}

export function useProjectHref() {
  return useStudioScope() ? studioHref : unchanged;
}

export default function StudioProjectLink({ href, ...props }: ComponentProps<typeof Link>) {
  const route = useProjectHref();
  return <Link {...props} href={typeof href === "string" ? route(href) : href} />;
}
