import { Fragment, type ReactNode } from "react";

type Props = { answer: string; activeId: string | null; onCite: (id: string) => void };

const CITATION = /\[(E\d+(?:\s*,\s*E\d+)*)\]/g;

/** Renders the answer's light markdown (headings, bullets, bold) with clickable [E#] citation chips. */
export default function AnswerView({ answer, activeId, onCite }: Props) {
  const inline = (text: string): ReactNode[] =>
    text.split(CITATION).map((part, i) => {
      if (i % 2 === 1) {
        return part.split(/\s*,\s*/).map((id) => (
          <button
            key={`${i}-${id}`}
            onClick={() => onCite(id)}
            className={`mx-0.5 rounded-btn px-1.5 py-0.5 align-baseline text-xs font-semibold ${
              activeId === id ? "bg-accent text-white" : "bg-surface-alt text-accent-dark hover:bg-accent hover:text-white"
            }`}
          >
            {id}
          </button>
        ));
      }
      return part.split(/\*\*(.+?)\*\*/g).map((t, j) => (j % 2 ? <strong key={`${i}-${j}`}>{t}</strong> : t));
    });

  return (
    <div className="space-y-3 leading-7">
      {answer.split("\n").map((raw, i) => {
        const line = raw.trim();
        if (!line) return <Fragment key={i} />;
        if (/^#{1,4}\s/.test(line)) {
          return (
            <h3 key={i} className="pt-2 text-lg">
              {line.replace(/^#+\s*/, "")}
            </h3>
          );
        }
        if (/^[-*•]\s/.test(line)) {
          return (
            <p key={i} className="relative pl-5 before:absolute before:left-0 before:text-accent before:content-['■']">
              {inline(line.replace(/^[-*•]\s*/, ""))}
            </p>
          );
        }
        return <p key={i}>{inline(line)}</p>;
      })}
    </div>
  );
}
