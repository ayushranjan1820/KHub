"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import AnswerView from "@/components/AnswerView";
import EvidenceRail from "@/components/EvidenceRail";
import GraphCanvas from "@/components/GraphCanvas";
import LineageDrawer from "@/components/LineageDrawer";
import { api, askStream, type AskResponse, type Evidence, useSession } from "@/lib/api";

const STEP_LABELS: Record<string, string> = {
  route: "Understanding the question",
  retrieve: "Querying graph, SQL and documents",
  answer: "Writing a cited answer",
  check_citations: "Checking every citation",
  propose_decision: "Drafting a decision for approval",
};

function AskPage() {
  const question = useSearchParams().get("q") ?? "";
  const session = useSession();
  const [steps, setSteps] = useState<string[]>([]);
  const [draft, setDraft] = useState("");
  const [result, setResult] = useState<AskResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [lineageFor, setLineageFor] = useState<Evidence | null>(null);
  const [createdDecision, setCreatedDecision] = useState<string | null>(null);

  useEffect(() => {
    if (!question || !session) return;
    setSteps([]);
    setDraft("");
    setResult(null);
    setError(null);
    setCreatedDecision(null);
    askStream(question, {
      onStep: (node) => {
        setSteps((s) => [...s, node]);
        if (node === "check_citations") setDraft("");
      },
      onToken: (text) => setDraft((d) => d + text),
      onResult: setResult,
      onError: setError,
    }).catch((e: Error) => setError(e.message));
  }, [question, session]);

  const cite = (id: string) => {
    setActiveId(id);
    document.getElementById(`evidence-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const createDecision = async () => {
    if (!result?.suppliers[0]) return;
    const created = await api<{ decision_id: string }>("/decisions", {
      method: "POST",
      body: JSON.stringify({
        supplier_id: result.suppliers[0].id,
        type: "RE-REVIEW",
        rationale: result.answer.replace(/\s*\[E\d+(?:\s*,\s*E\d+)*\]/g, ""),
        evidence: result.evidence.filter((e) => e.ref && e.kind !== "DECISION").map((e) => e.ref),
        similar_to: result.evidence.filter((e) => e.kind === "DECISION").map((e) => e.ref),
      }),
    });
    setCreatedDecision(created.decision_id);
  };

  return (
    <div className="grid gap-10 lg:grid-cols-12">
      <section className="space-y-6 lg:col-span-8">
        <div>
          <p className="text-sm text-muted">
            {session?.user.title} · as of {result?.as_of ?? "today"}
          </p>
          <h1 className="mt-1 text-3xl">{question}</h1>
        </div>

        {!result && !error && (
          <ol className="space-y-1 text-sm">
            {Object.entries(STEP_LABELS).map(([node, label]) => (
              <li key={node} className={steps.includes(node) ? "text-ink" : "text-line"}>
                {steps.includes(node) ? "■" : "□"} {label}
              </li>
            ))}
          </ol>
        )}
        {error && <p className="text-risk-high">{error}</p>}
        {!result && draft && <p className="whitespace-pre-line text-muted">{draft}</p>}

        {result && (
          <>
            <AnswerView answer={result.answer} activeId={activeId} onCite={cite} />
            <div className="flex flex-wrap items-center gap-3 border-t border-line pt-5 text-sm">
              {result.draft_decision_id ? (
                <Link href={`/decisions#${result.draft_decision_id}`} className="btn-primary">
                  Review draft decision {result.draft_decision_id}
                </Link>
              ) : createdDecision ? (
                <Link href={`/decisions#${createdDecision}`} className="btn-primary">
                  Draft {createdDecision} created
                </Link>
              ) : (
                result.suppliers.length > 0 && (
                  <button onClick={createDecision} className="btn-primary">
                    Create decision
                  </button>
                )
              )}
              {result.suppliers.map((s) => (
                <Link key={s.id} href={`/explore?supplier=${s.id}`} className="btn-secondary">
                  Explore {s.name}
                </Link>
              ))}
            </div>
            {result.errors.length > 0 && <p className="text-xs text-muted">Notes: {result.errors.join("; ")}</p>}
            {result.suppliers[0] && (
              <div>
                <h2 className="mb-3 text-xl">Ownership and context graph</h2>
                <GraphCanvas supplierId={result.suppliers[0].id} height={380} />
              </div>
            )}
          </>
        )}
      </section>

      <div className="lg:col-span-4">
        {result && (
          <EvidenceRail
            evidence={result.evidence}
            withheld={result.withheld}
            activeId={activeId}
            onOpen={(e) => {
              setActiveId(e.id);
              setLineageFor(e);
            }}
          />
        )}
      </div>
      <LineageDrawer evidence={lineageFor} onClose={() => setLineageFor(null)} />
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <AskPage />
    </Suspense>
  );
}
