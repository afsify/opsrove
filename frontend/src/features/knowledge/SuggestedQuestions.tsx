import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import type { Tools } from "../platform/Workspace";

type Result =
  | { phase: "loading" | "error" | "denied" | "unavailable" }
  | { phase: "ready"; questions: string[] };

export function SuggestedQuestions({
  api,
  choose,
  recovery,
  onDenied,
  documentId,
  onOpenPreparationGuide,
}: Pick<Tools, "api"> & {
  choose: (question: string) => void;
  recovery?: boolean;
  onDenied?: () => void;
  documentId?: number;
  onOpenPreparationGuide?: () => void;
}) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<Result>({ phase: "loading" });
  const pendingSelection = useRef<AbortController | null>(null);
  const documentExamples = documentId !== undefined;
  const empty = result.phase === "ready" && result.questions.length === 0;
  const load = useCallback(
    (signal: AbortSignal): Promise<string[]> =>
      api(
        "suggestions",
        documentId === undefined ? {} : { id: documentId },
        undefined,
        signal,
      ),
    [api, documentId],
  );
  const showError = useCallback(
    (error: { status?: number }) => {
      if (error.status === 403) onDenied?.();
      setResult({
        phase:
          error.status === 403
            ? "denied"
            : error.status === 404 && documentExamples
              ? "unavailable"
              : "error",
      });
    },
    [documentExamples, onDenied],
  );

  function refresh() {
    pendingSelection.current?.abort();
    setResult({ phase: "loading" });
    setAttempt((value) => value + 1);
  }
  useEffect(() => {
    window.addEventListener("focus", refresh);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") refresh();
    }, 30_000);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, []);
  useLayoutEffect(() => () => pendingSelection.current?.abort(), [load]);
  useLayoutEffect(() => {
    const request = new AbortController();
    load(request.signal).then(
      (questions) => {
        if (!request.signal.aborted) setResult({ phase: "ready", questions });
      },
      (error: { status?: number }) => {
        if (!request.signal.aborted) showError(error);
      },
    );
    return () => request.abort();
  }, [load, attempt, showError]);

  async function chooseQuestion(question: string) {
    if (!documentExamples) {
      choose(question);
      return;
    }
    if (pendingSelection.current) return;
    const request = new AbortController();
    pendingSelection.current = request;
    setResult({ phase: "loading" });
    try {
      const current = await load(request.signal);
      if (request.signal.aborted) return;
      setResult({ phase: "ready", questions: current });
      if (current.includes(question)) choose(question);
    } catch (error) {
      if (!request.signal.aborted) showError(error as { status?: number });
    } finally {
      if (pendingSelection.current === request) pendingSelection.current = null;
    }
  }

  return (
    <div className="suggested-questions">
      <h3>
        {documentExamples
          ? "Example questions from this document"
          : "Suggested questions"}
      </h3>
      {recovery && result.phase === "ready" && result.questions.length > 0 && (
        <p>Try a different question that your documents can answer.</p>
      )}
      <div role="status">
        {result.phase === "loading" &&
          (documentExamples
            ? "Checking example questions."
            : "Loading suggested questions.")}
        {result.phase === "unavailable" &&
          "This document is no longer available."}
        {result.phase === "denied" &&
          "Suggestions are unavailable with your current access."}
        {result.phase === "error" && "Could not load suggested questions."}
        {empty &&
          (documentExamples
            ? "This document uploaded successfully. No verified example questions were found for this document."
            : "No supported suggestions are currently available.")}
      </div>
      {documentExamples &&
        empty &&
        (onOpenPreparationGuide ? (
          <button type="button" onClick={onOpenPreparationGuide}>
            Open document preparation guide
          </button>
        ) : (
          <p>
            Ask your document administrator to review how the facts are written.
          </p>
        ))}
      {result.phase === "error" && (
        <button type="button" onClick={refresh}>
          Retry suggestions
        </button>
      )}
      {result.phase === "ready" && result.questions.length > 0 && (
        <ul>
          {result.questions.map((question) => (
            <li key={question}>
              <button
                type="button"
                onClick={() => void chooseQuestion(question)}
              >
                {question}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
