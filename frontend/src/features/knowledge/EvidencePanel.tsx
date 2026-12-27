import { useEffect, useId, useRef, useState } from "react";
import type { Tools } from "../platform/Workspace";

type Evidence = {
  name: string;
  section: string;
  version: number;
  quote: string;
  first_line: number;
  last_line: number;
  context: { line: number; text: string }[];
};

type Result =
  | { phase: "loading" | "unavailable" | "error" }
  | { phase: "ready"; evidence: Evidence };

export function EvidencePanel({
  api,
  id,
  close,
}: Pick<Tools, "api"> & { id: number; close: () => void }) {
  const heading = useId();
  const closeButton = useRef<HTMLButtonElement>(null);
  const [result, setResult] = useState<Result>({ phase: "loading" });
  const [attempt, setAttempt] = useState(0);
  const refresh = () => {
    setResult({ phase: "loading" });
    setAttempt((current) => current + 1);
  };

  useEffect(() => {
    closeButton.current?.focus();
    window.addEventListener("focus", refresh);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, 30_000);
    return () => {
      window.removeEventListener("focus", refresh);
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const request = new AbortController();
    api(
      "citation",
      { id, include_context: true },
      undefined,
      request.signal,
    ).then(
      (evidence: Evidence) => {
        if (!request.signal.aborted) setResult({ phase: "ready", evidence });
      },
      (error: { status?: number }) => {
        if (!request.signal.aborted) {
          setResult({
            phase:
              error.status === 403 || error.status === 404
                ? "unavailable"
                : "error",
          });
        }
      },
    );
    return () => request.abort();
  }, [api, id, attempt]);

  const evidence = result.phase === "ready" ? result.evidence : null;
  return (
    <section
      className="evidence-panel"
      aria-labelledby={heading}
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          close();
        }
      }}
    >
      <header>
        <h3 id={heading}>Source evidence [{id}]</h3>
        <button ref={closeButton} type="button" onClick={close}>
          Close evidence
        </button>
      </header>
      <div role="status" aria-live="polite">
        {result.phase === "loading" && "Loading source evidence…"}
        {result.phase === "unavailable" &&
          "Source unavailable. It may have been removed or your access may have changed."}
        {result.phase === "error" && "Could not load source evidence."}
      </div>
      {result.phase === "error" && (
        <button type="button" onClick={refresh}>
          Retry evidence
        </button>
      )}
      {evidence && (
        <>
          <h4>{evidence.name}</h4>
          <p>
            {evidence.section && <>{evidence.section} · </>}v{evidence.version}{" "}
            ·{" "}
            {evidence.first_line === evidence.last_line
              ? `Line ${evidence.first_line}`
              : `Lines ${evidence.first_line}–${evidence.last_line}`}
          </p>
          <blockquote className="evidence-quote" aria-label="Exact quotation">
            {evidence.quote}
          </blockquote>
          <ol className="evidence-lines" aria-label="Source context">
            {evidence.context.map(({ line, text }) => {
              const cited =
                line >= evidence.first_line && line <= evidence.last_line;
              return (
                <li key={line} className={cited ? "cited-line" : undefined}>
                  <span aria-label={`Line ${line}${cited ? ", cited" : ""}`}>
                    {line}
                  </span>
                  {cited ? <mark>{text}</mark> : <span>{text}</span>}
                </li>
              );
            })}
          </ol>
        </>
      )}
    </section>
  );
}
