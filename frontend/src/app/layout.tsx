import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";

import "@/app/globals.css";
import { DemoAuthPill } from "@/components/demo-auth-pill";
import { AppProviders } from "@/providers/app-providers";

export const metadata: Metadata = {
  title: process.env.NEXT_PUBLIC_APP_NAME ?? "Agentic Commerce India",
  description:
    "Autonomous Agentic Commerce Platform for India — Hybrid Search & Multi-Agent AI Workspace",
};

interface RootLayoutProps {
  children: ReactNode;
}

export default function RootLayout({ children }: RootLayoutProps) {
  return (
    <html lang="en-IN">
      <body className="min-h-screen bg-slate-50 font-sans">
        <AppProviders>
          <header className="sticky top-0 z-40 border-b bg-background/95 backdrop-blur">
            <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6 lg:px-8">
              <Link href="/" className="text-sm font-bold tracking-tight">
                {process.env.NEXT_PUBLIC_APP_NAME ?? "Agentic Commerce India"}
              </Link>
              <nav className="flex flex-wrap items-center gap-2 text-xs font-medium">
                <Link
                  href="/"
                  className="text-muted-foreground transition hover:text-foreground"
                >
                  AI Shopping Assistant
                </Link>
                <Link
                  href="/catalog"
                  className="rounded-md bg-primary/10 px-2.5 py-1.5 text-primary transition hover:bg-primary/20"
                >
                  Catalog & Hybrid Search
                </Link>
                <Link
                  href="/watchlist"
                  className="rounded-md border px-2.5 py-1.5 text-foreground transition hover:bg-muted"
                >
                  Watchlist
                </Link>
                <Link
                  href="/ondc"
                  className="rounded-md border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-amber-950 transition hover:bg-amber-100"
                >
                  ONDC Network
                </Link>
                <Link
                  href="/checkout"
                  className="rounded-md border px-2.5 py-1.5 text-foreground transition hover:bg-muted"
                >
                  Checkout
                </Link>
                <Link
                  href="/orders"
                  className="rounded-md border px-2.5 py-1.5 text-foreground transition hover:bg-muted"
                >
                  Orders &amp; Resolution
                </Link>
                <Link
                  href="/ops"
                  className="rounded-md bg-slate-900 px-2.5 py-1.5 text-white transition hover:bg-slate-800"
                >
                  Ops Governance
                </Link>
                <DemoAuthPill />
              </nav>
            </div>
          </header>
          {children}
        </AppProviders>
      </body>
    </html>
  );
}
