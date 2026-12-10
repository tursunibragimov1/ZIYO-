import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "ZIYO+ — Bilim. Imkoniyat. Kelajak.",
  description: "Talabalar uchun sun'iy intellekt ta'lim platformasi: referat, taqdimot, test simulyatori, AI ustoz va mening fanlarim.",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="uz">
      <body>{children}</body>
    </html>
  );
}
