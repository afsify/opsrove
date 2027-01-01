import { useLayoutEffect, useRef, useState } from "react";
import type { Tools } from "../platform/Workspace";

type Passage = {
  passage: number;
  doc: number;
  version: number;
  first_line: number;
  last_line: number;
  name: string;
  section: string;
  quote: string;
};
type Matches = { matches: Passage[]; truncated: boolean };
type Result =
  | { phase: "idle" | "loading" | "error" | "denied" }
  | { phase: "ready"; value: Matches };

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function positiveSafeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

function isPassage(value: unknown): value is Passage {
  return isRecord(value) &&
    positiveSafeInteger(value.passage) && positiveSafeInteger(value.doc) &&
    positiveSafeInteger(value.version) && positiveSafeInteger(value.first_line) &&
    positiveSafeInteger(value.last_line) && value.last_line >= value.first_line &&
    typeof value.name === "string" && typeof value.section === "string" &&
    typeof value.quote === "string";
}

function isMatches(value: unknown): value is Matches {
  return isRecord(value) && typeof value.truncated === "boolean" &&
    Array.isArray(value.matches) && value.matches.length <= 20 &&
    value.matches.every(isPassage) &&
    new Set(value.matches.map((row) => row.passage)).size === value.matches.length;
}

export function PassageSearch({ api }: Pick<Tools, "api">) {
  const [target, setTarget] = useState("");
  const [result, setResult] = useState<Result>({ phase: "idle" });
  const current = useRef<AbortController | null>(null);

  function clear() {
    current.current?.abort();
    current.current = null;
    setResult({ phase: "idle" });
  }

  useLayoutEffect(() => {
    clear();
    window.addEventListener("focus", clear);
    document.addEventListener("visibilitychange", clear);
    return () => {
      current.current?.abort();
      current.current = null;
      window.removeEventListener("focus", clear);
      document.removeEventListener("visibilitychange", clear);
    };
  }, [api]);

  async function search() {
    clear();
    if (!target.trim() || target.length > 120) return;
    const request = new AbortController();
    current.current = request;
    setResult({ phase: "loading" });
    try {
      const value: unknown = await api("passage-search", { target }, undefined, request.signal);
      if (request.signal.aborted || current.current !== request) return;
      setResult(isMatches(value) ? { phase: "ready", value } : { phase: "error" });
    } catch (error) {
      if (request.signal.aborted || current.current !== request) return;
      const status = (error as { status?: number })?.status;
      setResult({ phase: status === 401 || status === 403 ? "denied" : "error" });
    } finally {
      if (current.current === request) current.current = null;
    }
  }

  return (
    <div>
      <h3>Find passages</h3>
      <p>Search for text from a procedure to find matching source lines.</p>
      <form aria-label="Passage search" onSubmit={(event) => {
        event.preventDefault();
        void search();
      }}>
        <label>
          Passage text
          <input
            type="search"
            required
            maxLength={120}
            value={target}
            onChange={(event) => {
              clear();
              setTarget(event.target.value);
            }}
          />
        </label>
        <button type="submit" disabled={!target.trim()}>Find passages</button>
      </form>
      {result.phase === "loading" && <p role="status">Searching passages…</p>}
      {result.phase === "denied" && <p role="alert">Passage search is unavailable with your current access.</p>}
      {result.phase === "error" && <p role="alert">Could not load matching passages.</p>}
      {result.phase === "ready" && (
        <>
          <h4>Matching passages</h4>
          {!result.value.matches.length && <p role="status">No passages match this text.</p>}
          {result.value.truncated && <p role="status">Showing the first 20 matches. Refine the search to narrow the list.</p>}
          <ol>
            {result.value.matches.map((row) => (
              <li key={row.passage}>
                <p>
                  {row.name} · Version {row.version} · {row.first_line === row.last_line
                    ? `Line ${row.first_line}`
                    : `Lines ${row.first_line}–${row.last_line}`}
                  {row.section && ` · ${row.section}`}
                </p>
                <pre>{row.quote}</pre>
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}
