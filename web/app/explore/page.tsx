"use client";

import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import GraphCanvas from "@/components/GraphCanvas";
import { api, type GraphNode, type Supplier, useSession } from "@/lib/api";
import { tokens } from "@/lib/theme";

const LAYERS = [
  { key: "entity", label: "Knowledge graph" },
  { key: "sanctioned", label: "Sanctions matches" },
  { key: "context", label: "Facts and episodes" },
  { key: "decision", label: "Decisions" },
];
const START = new Date("2015-01-01").getTime();
const DAY = 86_400_000;

function ExplorePage() {
  const session = useSession();
  const initial = useSearchParams().get("supplier") ?? "S-0412";
  const [suppliers, setSuppliers] = useState<Supplier[]>([]);
  const [supplierId, setSupplierId] = useState(initial);
  const [hidden, setHidden] = useState<string[]>([]);
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const totalDays = Math.floor((Date.now() - START) / DAY);
  const [day, setDay] = useState(totalDays);
  const asOf = day >= totalDays ? undefined : new Date(START + day * DAY).toISOString().slice(0, 10);

  useEffect(() => {
    if (session) api<Supplier[]>("/graph/suppliers").then(setSuppliers).catch(() => setSuppliers([]));
  }, [session]);

  return (
    <div className="grid gap-8 lg:grid-cols-12">
      <aside className="space-y-6 lg:col-span-3">
        <h1 className="text-3xl">Graph explorer</h1>
        <label className="block text-sm">
          <span className="text-muted">Supplier</span>
          <select
            value={supplierId}
            onChange={(e) => {
              setSupplierId(e.target.value);
              setSelected(null);
            }}
            className="mt-1 h-10 w-full rounded-btn border border-line bg-white px-2"
          >
            {suppliers.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <label className="block text-sm">
          <span className="text-muted">As of: </span>
          <strong>{asOf ?? "today"}</strong>
          <input
            type="range"
            min={0}
            max={totalDays}
            value={day}
            onChange={(e) => setDay(Number(e.target.value))}
            className="mt-2 w-full accent-[#FD5108]"
          />
          <span className="text-xs text-muted">Edges outside their valid_from / valid_to window are hidden.</span>
        </label>
        <fieldset className="space-y-2 text-sm">
          <legend className="mb-1 text-muted">Layers</legend>
          {LAYERS.map((layer) => (
            <label key={layer.key} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={!hidden.includes(layer.key)}
                onChange={() =>
                  setHidden((h) => (h.includes(layer.key) ? h.filter((k) => k !== layer.key) : [...h, layer.key]))
                }
              />
              <span className="inline-block h-3 w-3" style={{ background: tokens.color.graph[layer.key] }} />
              {layer.label}
            </label>
          ))}
        </fieldset>
        {selected && (
          <div className="card p-4 text-sm">
            <p className="text-xs text-muted">{selected.label}</p>
            <p className="font-serif text-lg font-bold">{selected.caption}</p>
            <dl className="mt-2 space-y-1">
              {Object.entries(selected.props).map(([k, v]) => (
                <div key={k} className="grid grid-cols-[7rem_1fr] gap-2">
                  <dt className="text-muted">{k}</dt>
                  <dd className="break-words">{Array.isArray(v) ? v.join(", ") : String(v)}</dd>
                </div>
              ))}
            </dl>
          </div>
        )}
      </aside>
      <section className="lg:col-span-9">
        {session && <GraphCanvas supplierId={supplierId} asOf={asOf} hiddenLayers={hidden} height={680} onSelect={setSelected} />}
      </section>
    </div>
  );
}

export default function Page() {
  return (
    <Suspense>
      <ExplorePage />
    </Suspense>
  );
}
