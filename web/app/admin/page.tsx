"use client";

import { useCallback, useEffect, useState } from "react";

import { api, useSession } from "@/lib/api";

type Status = {
  llm_model: string;
  embedding_model: string;
  as_of: string;
  graph: { label: string; count: number }[];
  documents: { doc_id: string; title: string; kind: string; access_level: string; chunks: number; ingested_at: string }[];
  open_reviews: number;
};

type ReviewItem = {
  review_id: string;
  status: string;
  score: number;
  reason: string;
  supplier_name: string;
  supplier_country: string;
  candidate_lei: string;
  candidate_name: string;
  candidate_country: string;
  resolved_by: string | null;
};

export default function AdminPage() {
  const session = useSession();
  const isPartner = session?.user.roles.includes("risk_partner") ?? false;
  const [status, setStatus] = useState<Status | null>(null);
  const [queue, setQueue] = useState<ReviewItem[]>([]);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Status>("/admin/status").then(setStatus).catch((e: Error) => setMessage(e.message));
    api<ReviewItem[]>("/admin/review-queue").then(setQueue).catch(() => setQueue([]));
  }, []);

  useEffect(() => {
    if (session) load();
  }, [session, load]);

  const run = async (label: string, action: () => Promise<unknown>) => {
    setMessage(`${label}…`);
    try {
      await action();
      setMessage(`${label}: done`);
      load();
    } catch (e) {
      setMessage(`${label}: ${(e as Error).message}`);
    }
  };

  return (
    <div className="space-y-10 bg-surface-alt p-6">
      <div className="flex items-end justify-between">
        <div>
          <h1 className="text-3xl">Admin</h1>
          <p className="mt-1 text-sm text-muted">
            LLM {status?.llm_model || "not configured"} · embeddings {status?.embedding_model} · as of {status?.as_of}
          </p>
        </div>
        <button
          className="btn-primary"
          disabled={!isPartner}
          title={isPartner ? "" : "Risk Partner only"}
          onClick={() => run("Ingestion", () => api("/admin/ingest", { method: "POST" }))}
        >
          Run ingestion
        </button>
      </div>
      {message && <p className="text-sm">{message}</p>}

      <section>
        <h2 className="mb-3 text-xl">Graph contents</h2>
        <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
          {status?.graph.map((g) => (
            <div key={g.label} className="card p-3">
              <p className="text-xs text-muted">{g.label}</p>
              <p className="font-serif text-2xl font-bold">{g.count}</p>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h2 className="mb-3 text-xl">Entity-resolution review queue ({status?.open_reviews ?? 0} open)</h2>
        <table className="w-full bg-white text-sm">
          <thead className="border-b border-line text-left text-muted">
            <tr>
              <th className="p-3">ERP supplier</th>
              <th className="p-3">Candidate (GLEIF)</th>
              <th className="p-3">Score</th>
              <th className="p-3">Status</th>
              <th className="p-3" />
            </tr>
          </thead>
          <tbody>
            {queue.map((r) => (
              <tr key={r.review_id} className="border-b border-line">
                <td className="p-3">
                  {r.supplier_name} ({r.supplier_country})
                </td>
                <td className="p-3">
                  {r.candidate_name} ({r.candidate_country})
                  <div className="text-xs text-muted">{r.candidate_lei}</div>
                </td>
                <td className="p-3">{r.score.toFixed(3)}</td>
                <td className="p-3">{r.status}</td>
                <td className="space-x-2 p-3 text-right">
                  {r.status === "OPEN" && isPartner && (
                    <>
                      <button
                        className="btn-primary h-8 px-3"
                        onClick={() =>
                          run("Accept match", () =>
                            api(`/admin/review-queue/${r.review_id}`, { method: "POST", body: JSON.stringify({ accept: true }) }),
                          )
                        }
                      >
                        Accept
                      </button>
                      <button
                        className="btn-secondary h-8 px-3"
                        onClick={() =>
                          run("Reject match", () =>
                            api(`/admin/review-queue/${r.review_id}`, { method: "POST", body: JSON.stringify({ accept: false }) }),
                          )
                        }
                      >
                        Reject
                      </button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <section>
        <h2 className="mb-3 text-xl">Documents</h2>
        <table className="w-full bg-white text-sm">
          <thead className="border-b border-line text-left text-muted">
            <tr>
              <th className="p-3">Document</th>
              <th className="p-3">Kind</th>
              <th className="p-3">Access</th>
              <th className="p-3">Chunks</th>
              <th className="p-3">Ingested</th>
            </tr>
          </thead>
          <tbody>
            {status?.documents.map((d) => (
              <tr key={d.doc_id} className="border-b border-line">
                <td className="p-3">{d.title}</td>
                <td className="p-3">{d.kind}</td>
                <td className="p-3">{d.access_level}</td>
                <td className="p-3">{d.chunks}</td>
                <td className="p-3 text-xs text-muted">{d.ingested_at?.slice(0, 19)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
    </div>
  );
}
