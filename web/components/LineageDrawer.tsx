"use client";

import { useEffect, useState } from "react";

import { api, type Evidence, type Lineage } from "@/lib/api";

type Props = { evidence: Evidence | null; onClose: () => void };

/** Slide-over showing where a cited fact came from: source, page/span, method, confidence, who can see it. */
export default function LineageDrawer({ evidence, onClose }: Props) {
  const [lineage, setLineage] = useState<Lineage | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setLineage(null);
    setError(null);
    if (!evidence?.ref) return;
    api<Lineage>(`/graph/lineage?ref=${encodeURIComponent(evidence.ref)}`)
      .then(setLineage)
      .catch((e: Error) => setError(e.message));
  }, [evidence]);

  if (!evidence) return null;
  return (
    <div className="fixed inset-0 z-20 flex justify-end bg-black/20" onClick={onClose}>
      <div className="h-full w-full max-w-md overflow-y-auto bg-white p-6 shadow-xl" onClick={(e) => e.stopPropagation()}>
        <div className="mb-4 flex items-start justify-between">
          <h2 className="text-xl">Lineage · {evidence.id}</h2>
          <button onClick={onClose} className="text-2xl leading-none text-muted" aria-label="Close">
            ×
          </button>
        </div>
        <p className="mb-4 text-sm">{evidence.statement}</p>
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-3 gap-y-2 text-sm">
          <dt className="text-muted">Source</dt>
          <dd>{evidence.source}</dd>
          <dt className="text-muted">Valid</dt>
          <dd>
            {evidence.valid_from ?? "—"} → {evidence.valid_to ?? "now"}
          </dd>
          {lineage &&
            Object.entries(lineage.lineage).map(([key, value]) => (
              <div key={key} className="contents">
                <dt className="text-muted">{key.replaceAll("_", " ")}</dt>
                <dd className="break-all">{Array.isArray(value) ? value.join(", ") : String(value ?? "—")}</dd>
              </div>
            ))}
          {lineage && (
            <>
              <dt className="text-muted">Access</dt>
              <dd>
                {lineage.access_level} · visible to {lineage.visible_to_roles.join(", ")}
              </dd>
            </>
          )}
        </dl>
        {lineage?.content && (
          <blockquote className="mt-5 whitespace-pre-line border-l-4 border-accent bg-surface-alt p-3 text-sm">
            {lineage.content}
          </blockquote>
        )}
        {!evidence.ref && <p className="mt-4 text-sm text-muted">Derived from a query; no stored source record.</p>}
        {error && <p className="mt-4 text-sm text-risk-high">{error}</p>}
      </div>
    </div>
  );
}
