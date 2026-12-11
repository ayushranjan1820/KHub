"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { api, type Supplier, useSession } from "@/lib/api";

const SUGGESTED = [
  "Who is the ultimate parent of Sunrise Chem, and is anyone in its ownership chain on a sanctions list?",
  "Was Sunrise Chem or its parent sanctioned when we signed the 2024 MSA, and how did we approve it?",
  "Which of our top-5 suppliers by FY26 spend have contracts that allow sub-processing of personal data?",
  "Summarise the termination and liability caps in Sunrise Chem's contract and how they differ from our policy.",
  "CloudNova is in the same situation now. What did we do in similar cases?",
  "Draft the renewal risk memo for Sunrise Chem.",
];

export default function Home() {
  const router = useRouter();
  const session = useSession();
  const [question, setQuestion] = useState("");
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);

  useEffect(() => {
    if (session) api<Supplier[]>("/graph/suppliers").then(setSuppliers).catch(() => setSuppliers([]));
  }, [session]);

  const ask = (q: string) => q.trim() && router.push(`/ask?q=${encodeURIComponent(q.trim())}`);

  return (
    <div className="space-y-14">
      <section className="max-w-3xl pt-6">
        <h1 className="text-5xl leading-tight">Know every third party, and why you trusted them</h1>
        <p className="mt-4 text-lg text-muted">
          Ask about ownership, sanctions, contracts and past decisions. Every answer is cited, time-aware and scoped to
          your role.
        </p>
        <form
          className="mt-8 flex"
          onSubmit={(e) => {
            e.preventDefault();
            ask(question);
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="Ask a question about a supplier…"
            className="h-14 flex-1 border border-r-0 border-ink px-4 text-base outline-none focus:border-accent"
          />
          <button className="btn-primary h-14 w-28 text-base">Ask</button>
        </form>
      </section>

      <section>
        <h2 className="mb-4 text-2xl">Suggested questions</h2>
        <div className="grid gap-4 md:grid-cols-3">
          {SUGGESTED.map((q) => (
            <button key={q} onClick={() => ask(q)} className="card p-5 text-left text-sm leading-6 hover:border-accent">
              {q}
            </button>
          ))}
        </div>
      </section>

      <section>
        <h2 className="mb-4 text-2xl">Featured: high-risk suppliers</h2>
        <div className="grid gap-4 md:grid-cols-3">
          {suppliers
            .filter((s) => s.risk_tier === "HIGH")
            .map((s) => (
              <Link key={s.id} href={`/explore?supplier=${s.id}`} className="card border-t-4 border-t-risk-high p-5">
                <p className="text-xs text-muted">{s.category}</p>
                <p className="mt-1 font-serif text-lg font-bold">{s.name}</p>
                <p className="mt-2 text-sm text-accent-dark">Explore ownership and context →</p>
              </Link>
            ))}
        </div>
      </section>
    </div>
  );
}
