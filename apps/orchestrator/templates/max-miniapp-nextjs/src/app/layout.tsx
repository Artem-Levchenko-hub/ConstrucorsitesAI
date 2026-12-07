import "@maxhub/max-ui/dist/styles.css";
import { existsSync } from "node:fs";
import { join } from "node:path";
import type { Metadata, Viewport } from "next";
import Script from "next/script";
import "./globals.css";

import { MaxAppProvider } from "@/components/MaxAppProvider";
import { omniaMaxConfig as app } from "@/lib/omnia/max-config";

export const metadata: Metadata = {
  title: app.app_name,
  description: app.summary,
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  // The modular entry point imports this manifest, including in standalone builds.
  const modular = existsSync(join(process.cwd(), "src/lib/modular/composition.json"));
  return (
    <html lang="ru">
      <body>
        <Script src="https://st.max.ru/js/max-web-app.js" strategy="beforeInteractive" />
        <MaxAppProvider>{children}</MaxAppProvider>
        {!modular && <Script src="/omnia-inspector.js" strategy="afterInteractive" />}
        <Script src="/omnia-remix-cta.js" strategy="afterInteractive" />
        {!modular && <Script src="/omnia-brief-narration.js" strategy="afterInteractive" />}
      </body>
    </html>
  );
}
