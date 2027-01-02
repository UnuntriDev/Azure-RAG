import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import { Suspense } from "react";

import "./globals.css";
import { AuthGuard } from "@/components/AuthGuard";
import { Header } from "@/components/Header";
import { Toaster } from "@/components/ui/sonner";
import { Providers } from "./providers";

const inter = Inter({
  variable: "--font-sans",
  subsets: ["latin"],
});

const mono = JetBrains_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Azure RAG Assistant",
  description: "Wgrywaj pliki PDF, Word, Excel i CSV i zadawaj pytania oparte na ich treści.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html
      lang="pl"
      className={`${inter.variable} ${mono.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col bg-background text-foreground">
        <Providers>
          <AuthGuard>
            <Header />
            <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-8">
              {/* Without it, a page script that loads late suspends hydration of the whole document,
                  and React then loses its place in the HTML and renders everything again (#418). Seen on
                  Next.js 15; 16.5 did not fail without it in 256 loads, so this is a precaution. */}
              <Suspense>{children}</Suspense>
            </main>
          </AuthGuard>
        </Providers>
        {/* On a phone, above the question box: lower down it covers the send button. */}
        <Toaster richColors mobileOffset={{ bottom: 208 }} />
      </body>
    </html>
  );
}
