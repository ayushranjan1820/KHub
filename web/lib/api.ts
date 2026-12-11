"use client";

import { useSyncExternalStore } from "react";

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// ---------------------------------------------------------------- types (mirror the FastAPI models)

export type User = { user_id: string; name: string; title: string; roles: string[]; allowed_levels: string[] };

export type Evidence = {
  id: string;
  kind: string;
  statement: string;
  source: string;
  ref: string | null;
  supplier_id: string | null;
  access_level: string;
  confidence: number;
  valid_from: string | null;
  valid_to: string | null;
};

export type AskResponse = {
  question: string;
  answer: string;
  evidence: Evidence[];
  withheld: number;
  suppliers: { id: string; name: string }[];
  intents: string[];
  draft_decision_id: string | null;
  errors: string[];
  as_of: string;
};

export type GraphNode = { id: string; label: string; caption: string; layer: string; props: Record<string, unknown> };
export type GraphRel = { id: string; from: string; to: string; type: string; props: Record<string, unknown> };
export type Neighbourhood = { supplier_id: string; nodes: GraphNode[]; rels: GraphRel[] };

export type Lineage = {
  ref: string;
  kind: string;
  access_level: string;
  visible_to_roles: string[];
  content: string;
  lineage: Record<string, unknown>;
};

export type Decision = {
  decision_id: string;
  type: string;
  status: "DRAFT" | "APPROVED" | "REJECTED";
  outcome: string | null;
  decided_at: string | null;
  rationale: string;
  risk_category: string | null;
  supplier_id: string;
  supplier: string;
  decided_by: string | null;
  policy_clause: string | null;
  evidence: string[];
  similar_to: string[];
  created_by: string | null;
};

export type Supplier = { id: string; name: string; risk_tier: string; category: string };

// ---------------------------------------------------------------- session (demo persona login)

type Session = { token: string; user: User };
const KEY = "tprm-session";
const listeners = new Set<() => void>();
let cached: Session | null | undefined;

function readSession(): Session | null {
  if (cached === undefined) {
    const raw = typeof window === "undefined" ? null : window.localStorage.getItem(KEY);
    cached = raw ? (JSON.parse(raw) as Session) : null;
  }
  return cached;
}

function writeSession(session: Session | null) {
  cached = session;
  if (session) window.localStorage.setItem(KEY, JSON.stringify(session));
  else window.localStorage.removeItem(KEY);
  listeners.forEach((notify) => notify());
}

export function useSession(): Session | null {
  return useSyncExternalStore(
    (notify) => {
      listeners.add(notify);
      return () => listeners.delete(notify);
    },
    readSession,
    () => null,
  );
}

export async function login(username: string): Promise<void> {
  const res = await fetch(`${API_URL}/auth/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
  });
  if (!res.ok) throw new Error(`Login failed (${res.status})`);
  const body = await res.json();
  writeSession({ token: body.access_token, user: body.user });
}

/** Log in as the default persona only if no session is stored (checked against storage, not render state). */
export function ensureSession(defaultUsername: string): void {
  if (!readSession()) login(defaultUsername).catch(() => undefined);
}

// ---------------------------------------------------------------- requests

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const session = readSession();
  const res = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(session ? { Authorization: `Bearer ${session.token}` } : {}),
      ...init.headers,
    },
  });
  if (res.status === 401) writeSession(null);
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}));
    throw new Error(detail.detail ?? `Request failed (${res.status})`);
  }
  return res.json() as Promise<T>;
}

export type StreamHandlers = {
  onStep: (node: string) => void;
  onToken: (text: string) => void;
  onResult: (result: AskResponse) => void;
  onError: (message: string) => void;
};

/** POST /ask/stream and parse the server-sent events (EventSource cannot POST). */
export async function askStream(question: string, handlers: StreamHandlers): Promise<void> {
  const session = readSession();
  const res = await fetch(`${API_URL}/ask/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${session?.token ?? ""}` },
    body: JSON.stringify({ question }),
  });
  if (!res.ok || !res.body) {
    handlers.onError(`Request failed (${res.status})`);
    return;
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const event = block.match(/^event: (.*)$/m)?.[1];
      const data = JSON.parse(block.match(/^data: (.*)$/m)?.[1] ?? "null");
      if (event === "step") handlers.onStep(data);
      else if (event === "token") handlers.onToken(data);
      else if (event === "result") handlers.onResult(data);
      else if (event === "error") handlers.onError(data);
    }
  }
}
