import { renderPwaIcon } from "../../pwa-app-icon";

const icons = {
  "yleum-192.png": { size: 192, variant: "desktop" },
  "yleum-512.png": { size: 512, variant: "desktop" },
  "yleum-maskable.png": { size: 512, variant: "maskable" },
} as const;

export const runtime = "nodejs";
export const dynamic = "force-static";

export function generateStaticParams() {
  return Object.keys(icons).map(icon => ({ icon }));
}

export async function GET(_request: Request, { params }: { params: Promise<{ icon: string }> }) {
  const { icon } = await params;
  if (!Object.hasOwn(icons, icon)) return new Response(null, { status: 404 });
  const { size, variant } = icons[icon as keyof typeof icons];
  return renderPwaIcon(size, variant);
}
