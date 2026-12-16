"use client";

import { useInfiniteQuery } from "@tanstack/react-query";
import { getModuleCatalog, type ModuleCatalogPage, type ModuleProject } from "@/lib/api/max-module-projects";
import type { PreviewCatalog } from "./MaxModulePreview";

export function previewProducts(page: ModuleCatalogPage): PreviewCatalog["items"] {
  return page.items.map(item => ({
    id: item.id, name: item.name, detail: item.description,
    price: item.price_minor / 100, stock: item.in_stock, category: item.category, photo: item.photo,
    bookable: item.bookable, kind: item.kind,
  }));
}

export function useModulePreviewCatalog(project: ModuleProject): PreviewCatalog | undefined {
  const enabled = project.composition.modules.includes("catalog");
  const catalog = useInfiniteQuery({
    queryKey: ["max-module-catalog", project.id, project.snapshot_id],
    queryFn: ({ pageParam, signal }) => getModuleCatalog(project.id, pageParam, signal),
    getNextPageParam: page => page.next_cursor ?? undefined,
    initialPageParam: null as string | null,
    enabled,
    refetchOnMount: "always",
    retry: false,
  });
  if (!enabled) return undefined;
  return {
    items: catalog.data?.pages.flatMap(page => previewProducts(page)) ?? [],
    pending: catalog.isPending,
    failed: catalog.isError,
    retry: () => void (catalog.isFetchNextPageError ? catalog.fetchNextPage() : catalog.refetch()),
    more: catalog.hasNextPage ? () => void catalog.fetchNextPage() : undefined,
    loadingMore: catalog.isFetchingNextPage,
  };
}
