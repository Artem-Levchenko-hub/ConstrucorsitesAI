import type { Metadata } from "next";

import { YleumLandingPage, yleumLandingMetadata } from "@/components/marketing/YleumLandingPage";

export function generateMetadata(): Metadata {
  return { ...yleumLandingMetadata(), alternates: { canonical: "/max/product" } };
}

export default YleumLandingPage;
