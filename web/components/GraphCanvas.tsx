"use client";

import type NVL from "@neo4j-nvl/base";
import type { Node, Relationship } from "@neo4j-nvl/base";
import dynamic from "next/dynamic";
import { useEffect, useMemo, useRef, useState } from "react";

import { api, type GraphNode, type Neighbourhood } from "@/lib/api";
import { tokens } from "@/lib/theme";

// NVL renders to a canvas/WebGL, so it only runs in the browser.
const InteractiveNvlWrapper = dynamic(() => import("@neo4j-nvl/react").then((m) => m.InteractiveNvlWrapper), {
  ssr: false,
});

type Props = {
  supplierId: string;
  asOf?: string;
  hiddenLayers?: string[];
  height?: number;
  onSelect?: (node: GraphNode | null) => void;
};

function colour(node: GraphNode): string {
  if (node.label === "Supplier") return tokens.color.accent;
  return tokens.color.graph[node.layer] ?? tokens.color.graph.entity;
}

export default function GraphCanvas({ supplierId, asOf, hiddenLayers = [], height = 560, onSelect }: Props) {
  const [data, setData] = useState<Neighbourhood | null>(null);
  const [error, setError] = useState<string | null>(null);
  const nvl = useRef<NVL>(null);

  useEffect(() => {
    const query = asOf ? `?as_of=${asOf}` : "";
    api<Neighbourhood>(`/graph/neighbourhood/${supplierId}${query}`)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, [supplierId, asOf]);

  const { nodes, rels } = useMemo(() => {
    const visible = (data?.nodes ?? []).filter((n) => !hiddenLayers.includes(n.layer));
    const ids = new Set(visible.map((n) => n.id));
    const nodes: Node[] = visible.map((n) => ({
      id: n.id,
      caption: n.caption.length > 40 ? `${n.caption.slice(0, 40)}…` : n.caption,
      color: colour(n),
      size: n.label === "Supplier" || n.label === "Company" ? 32 : 22,
    }));
    const rels: Relationship[] = (data?.rels ?? [])
      .filter((r) => ids.has(r.from) && ids.has(r.to))
      .map((r) => ({ id: r.id, from: r.from, to: r.to, caption: r.type, color: tokens.color.textMuted }));
    return { nodes, rels };
  }, [data, hiddenLayers]);

  if (error) return <p className="text-sm text-risk-high">{error}</p>;
  return (
    <div className="card overflow-hidden" style={{ height }}>
      <InteractiveNvlWrapper
        key={`${supplierId}-${asOf}-${hiddenLayers.join()}`}
        nodes={nodes}
        rels={rels}
        ref={nvl}
        nvlOptions={{ initialZoom: 0.9, disableTelemetry: true }}
        nvlCallbacks={{ onLayoutDone: () => nvl.current?.fit(nodes.map((n) => n.id)) }}
        mouseEventCallbacks={{
          onNodeClick: (node: Node) => onSelect?.(data?.nodes.find((n) => n.id === node.id) ?? null),
          onCanvasClick: () => onSelect?.(null),
          onPan: true,
          onZoomAndPan: true,
          onDrag: true,
        }}
      />
    </div>
  );
}
