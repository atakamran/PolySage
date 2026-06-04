import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "PolySage — AI Polymarket Trading Desk",
  description: "Copy top traders, generate AI news+odds signals, track everything in a live dashboard.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
