"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";

import { ensureSession, login, useSession } from "@/lib/api";

const NAV = [
  { href: "/", label: "Ask" },
  { href: "/explore", label: "Graph explorer" },
  { href: "/decisions", label: "Decisions" },
  { href: "/admin", label: "Admin" },
];

const PERSONAS = [
  { username: "priya.analyst", label: "Procurement Analyst" },
  { username: "arjun.partner", label: "Risk Partner" },
];

export default function Header() {
  const session = useSession();
  const pathname = usePathname();

  useEffect(() => {
    ensureSession(PERSONAS[0].username);
  }, [session]);

  return (
    <header className="border-b border-line">
      <div className="mx-auto flex h-16 max-w-[1280px] items-center gap-10 px-6">
        <Link href="/" className="flex items-center gap-2 font-serif text-xl font-bold">
          <span className="inline-block h-5 w-5 bg-accent" aria-hidden />
          TPRM Copilot
        </Link>
        <nav className="flex gap-6 text-sm">
          {NAV.map((item) => {
            const active = item.href === "/" ? pathname === "/" || pathname === "/ask" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                className={`border-b-2 py-5 ${active ? "border-accent font-semibold" : "border-transparent hover:border-line"}`}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>
        <label className="ml-auto flex items-center gap-2 text-sm text-muted">
          Persona
          <select
            className="h-9 rounded-btn border border-line bg-white px-2 text-ink"
            value={session?.user.user_id ?? PERSONAS[0].username}
            onChange={(e) => login(e.target.value)}
          >
            {PERSONAS.map((p) => (
              <option key={p.username} value={p.username}>
                {p.label}
              </option>
            ))}
          </select>
        </label>
      </div>
    </header>
  );
}
