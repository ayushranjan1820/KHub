import type { Decision } from "@/lib/api";

type Props = {
  decisions: Decision[];
  canApprove: boolean;
  onAction: (decisionId: string, action: "approve" | "reject") => void;
};

const STATUS_STYLE: Record<Decision["status"], string> = {
  DRAFT: "border-dashed border-accent text-accent",
  APPROVED: "border-ink text-ink",
  REJECTED: "border-risk-high text-risk-high",
};

/** Horizontal marker line (oldest → newest) above decision cards. */
export default function DecisionTimeline({ decisions, canApprove, onAction }: Props) {
  const ordered = [...decisions].sort((a, b) => (a.decided_at ?? "9999").localeCompare(b.decided_at ?? "9999"));
  return (
    <div className="space-y-8">
      <div className="relative flex items-center justify-between overflow-x-auto py-6">
        <div className="absolute inset-x-0 top-1/2 h-px bg-line" />
        {ordered.map((d) => (
          <a key={d.decision_id} href={`#${d.decision_id}`} className="relative z-10 flex flex-col items-center gap-1 px-2">
            <span className={`h-4 w-4 border-2 ${d.status === "DRAFT" ? "border-accent bg-white" : "border-ink bg-accent"}`} />
            <span className="text-xs font-semibold">{d.decision_id}</span>
            <span className="text-xs text-muted">{d.decided_at ?? "draft"}</span>
          </a>
        ))}
      </div>

      <div className="grid gap-4 md:grid-cols-2">
        {ordered.reverse().map((d) => (
          <article key={d.decision_id} id={d.decision_id} className="card p-5">
            <div className="mb-2 flex items-center gap-2 text-xs">
              <span className={`rounded-btn border px-2 py-0.5 font-semibold ${STATUS_STYLE[d.status]}`}>{d.status}</span>
              <span className="rounded-btn bg-surface-alt px-2 py-0.5">{d.type}</span>
              {d.risk_category && <span className="text-muted">{d.risk_category}</span>}
            </div>
            <h3 className="text-lg">
              {d.decision_id} · {d.supplier}
            </h3>
            <p className="mt-1 text-sm text-muted">
              {d.decided_by ? `${d.decided_by}, ${d.decided_at}` : `Drafted by ${d.created_by}`}
              {d.policy_clause && ` · policy ${d.policy_clause}`}
            </p>
            <p className="mt-3 line-clamp-5 text-sm">{d.rationale}</p>
            {d.evidence.length > 0 && (
              <p className="mt-3 text-xs text-muted">Evidence: {d.evidence.join(", ")}</p>
            )}
            {d.similar_to.length > 0 && <p className="text-xs text-muted">Precedents: {d.similar_to.join(", ")}</p>}
            {d.status === "DRAFT" && canApprove && (
              <div className="mt-4 flex gap-2">
                <button className="btn-primary h-9" onClick={() => onAction(d.decision_id, "approve")}>
                  Approve
                </button>
                <button className="btn-secondary h-9" onClick={() => onAction(d.decision_id, "reject")}>
                  Reject
                </button>
              </div>
            )}
          </article>
        ))}
      </div>
    </div>
  );
}
