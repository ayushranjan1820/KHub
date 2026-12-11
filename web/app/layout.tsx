import type { Metadata } from "next";
import { Inter, Source_Serif_4 } from "next/font/google";

import Header from "@/components/Header";

import "./globals.css";

const heading = Source_Serif_4({ subsets: ["latin"], variable: "--font-heading", weight: ["600", "700"] });
const body = Inter({ subsets: ["latin"], variable: "--font-body" });

export const metadata: Metadata = {
  title: "TPRM Copilot",
  description: "Know every third party, and why you trusted them.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${heading.variable} ${body.variable}`}>
      <body>
        <Header />
        <main className="mx-auto max-w-[1280px] px-6 py-10">{children}</main>
      </body>
    </html>
  );
}
