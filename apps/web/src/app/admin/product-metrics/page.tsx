import type { Metadata } from "next";
import { MetricsDashboard } from "@/components/product-metrics/MetricsDashboard";

export const dynamic = "force-dynamic";
export const metadata: Metadata = {
  title: "Продуктовая аналитика",
  robots: { index: false, follow: false, noarchive: true },
  referrer: "no-referrer",
};

export default function ProductMetricsPage() {
  return <MetricsDashboard />;
}
