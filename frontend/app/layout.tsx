import "@fontsource-variable/inter";
import "@fontsource-variable/geist";
import "@/components/arc/foundation.css";
import "./globals.css";
import "@/design-system/tokens.css";
import type { Metadata } from "next";
import Script from "next/script";
export const metadata: Metadata = {
  title: "Franquiliza",
  description: "Vendas, equipe e operação das suas lojas.",
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pt-BR" data-theme="light" data-accent="green">
      <body>
        <Script src="/runtime-config.js" strategy="beforeInteractive" />
        {children}
      </body>
    </html>
  );
}
