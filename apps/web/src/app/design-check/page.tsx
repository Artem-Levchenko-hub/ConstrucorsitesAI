import { headers } from "next/headers";
import { notFound } from "next/navigation";
import { DesignCheck } from "./DesignCheck";

export const metadata = { robots: { index: false, follow: false } };

// This shell has no tenant API, input URL or request parameters. The isolated
// browser supplies its checked design in memory after hydration.
export default async function DesignCheckPage() {
  if ((await headers()).get("x-yleum-design-check") !== "1") notFound();
  return <DesignCheck />;
}
