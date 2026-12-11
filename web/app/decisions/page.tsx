"use client";

import { useCallback, useEffect, useState } from "react";

import DecisionTimeline from "@/components/DecisionTimeline";
import { api, type Decision, useSession } from "@/lib/api";

export default function DecisionsPage() {
  const session = useSession();
  const [decisions, setDecisions] = useState<Decision[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api<Decision[]>("/decisions").then(setDecisions).catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    if (session) load();
  }, [session, load]);

  const act = async (decisionId: string, action: "approve" | "reject") => {
    try {
      await api(`/decisions/${decisionId}/${action}`, { method: "POST" });
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl">Decision traces</h1>
        <p className="mt-2 text-muted">
          Who decided, when, on what evidence and under which policy clause. Drafts proposed by the copilot wait for a
          Risk Partner.
        </p>
      </div>
      {error && <p className="text-risk-high">{error}</p>}
      <DecisionTimeline
        decisions={decisions}
        canApprove={session?.user.roles.includes("risk_partner") ?? false}
        onAction={act}
      />
    </div>
  );
}
