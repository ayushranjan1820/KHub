import type { Evidence } from "@/lib/api";

type Props = {
  evidence: Evidence[];
  withheld: number;
  activeId: string | null;
  onOpen: (evidence: Evidence) => void;
};

const LEVEL_STYLE: Record<string, string> = {
  PUBLIC: "text-muted",
  INTERNAL: "text-ink",
  CONFIDENTIAL: "text-risk-med",
  RESTRICTED: "text-risk-high",
};

export default function EvidenceRail({ evidence, withheld, activeId, onOpen }: Props) {
  return (
    <aside className="space-y-3">
      <h2 className="text-xl">Evidence</h2>
      {withheld > 0 && (
        <div className="rounded-card border-l-4 border-risk-high bg-surface-alt p-3 text-sm">
          {withheld} restricted source{withheld > 1 ? "s" : ""} withheld for your role.
        </div>
      )}
      {evidence.map((e) => (
        <button
          key={e.id}
          id={`evidence-${e.id}`}
          onClick={() => onOpen(e)}
          className={`card block w-full p-3 text-left text-sm ${activeId === e.id ? "border-accent ring-1 ring-accent" : ""}`}
        >
          <div className="mb-1 flex items-center gap-2 text-xs">
            <span className="font-bold text-accent">{e.id}</span>
            <span className="rounded-btn bg-surface-alt px-1.5 py-0.5">{e.kind}</span>
            <span className={LEVEL_STYLE[e.access_level] ?? ""}>{e.access_level}</span>
            {e.confidence < 1 && <span className="text-muted">conf {e.confidence.toFixed(2)}</span>}
          </div>
          <p className="line-clamp-4">{e.statement}</p>
          <p className="mt-1 text-xs text-muted">{e.source}</p>
        </button>
      ))}
    </aside>
  );
}
