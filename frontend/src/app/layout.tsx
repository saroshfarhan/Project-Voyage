import type { Metadata } from "next";
import { Providers } from "./providers";
import { LiveBootstrap } from "@/components/LiveBootstrap";
import "./globals.css";

export const metadata: Metadata = {
  title: "Project Voyage — Logistics Intelligence",
  description:
    "Real-time global logistics intelligence: vessel tracking, flight monitoring, and route risk scoring.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      {/*
       * bg-surface-900 + overflow-hidden here ensures the dark
       * background fills the viewport while the inner layout
       * controls scrolling on a per-panel basis.
       */}
      <body className="overflow-hidden bg-surface-900 text-slate-200 antialiased">
        <Providers>
          {/*
           * LiveBootstrap opens the WebSocket connection globally
           * so it persists across client-side navigations and is
           * not tied to any single page component.
           */}
          <LiveBootstrap />
          {children}
        </Providers>
      </body>
    </html>
  );
}
