import { useId, useLayoutEffect, useRef, useState, type Ref } from "react";
import type { Tools } from "../platform/Workspace";
import { validatePassageSource } from "./validatePassageSource";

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
  | { phase: "idle" | "loading" | "error" | "denied" | "keyword-scope" }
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

type VerifiedSource =
  | { phase: "idle" | "loading" | "unavailable" }
  | { phase: "ready"; match: Passage; body: string; lines: NonNullable<ReturnType<typeof validatePassageSource>> };

function hasDocumentAccess(value: unknown) {
  return isRecord(value) && value.live === true && value.subscribed === true &&
    isRecord(value.levels) &&
    positiveSafeInteger(value.levels.module) && positiveSafeInteger(value.levels.docs);
}

type DocumentScope = { id: number; version: number; name: string };

function isDocumentScope(value: unknown): value is DocumentScope {
  return isRecord(value) && positiveSafeInteger(value.id) &&
    positiveSafeInteger(value.version) && typeof value.name === "string" && Boolean(value.name);
}

const KEYWORD_LENGTH_LIMIT = 96;
const KEYWORD_OPERATORS = new Set([
  "and", "or", "not", "no", "never", "without", "except", "but", "exclude", "excluding",
]);

function validKeywords(value: string) {
  if (value.length > KEYWORD_LENGTH_LIMIT || /[^A-Za-z0-9 ]/.test(value)) return false;
  const tokens = value.toLowerCase().split(" ").filter(Boolean);
  return tokens.length >= 1 && tokens.length <= 6 &&
    tokens.every(token => token.length >= 2 && token.length <= 24 && !KEYWORD_OPERATORS.has(token));
}

export function PassageSearch({ api, workspace, documents, inputRef, fromRecovery }: Pick<Tools, "api"> & {
  workspace: string; documents: unknown[]; inputRef?: Ref<HTMLInputElement>; fromRecovery?: boolean;
}) {
  const [target, setTarget] = useState("");
  const [mode, setMode] = useState<"literal" | "keywords">("literal");
  const [targetAlso, setTargetAlso] = useState("");
  const [matchAny, setMatchAny] = useState(false);
  const [scope, setScope] = useState("");
  const choices = documents.filter(isDocumentScope);
  const selected = choices.find(row => String(row.id) === scope);
  const scopeKey = selected ? JSON.stringify([selected.id, selected.name, selected.version]) : "";
  const [result, setResult] = useState<Result>({ phase: "idle" });
  const current = useRef<AbortController | null>(null);
  const sourceRequest = useRef<AbortController | null>(null);
  const sourceExpiry = useRef<number | null>(null);
  const [source, setSource] = useState<VerifiedSource>({ phase: "idle" });
  const keywordHelp = useId();
  const keywords = mode === "keywords";
  const validQuery = keywords
    ? validKeywords(target)
    : Boolean(target.trim()) && target.length <= 120 && targetAlso.length <= 120 &&
      (!matchAny || Boolean(targetAlso.trim()));

  function abortSource() {
    sourceRequest.current?.abort();
    sourceRequest.current = null;
    if (sourceExpiry.current !== null) window.clearTimeout(sourceExpiry.current);
    sourceExpiry.current = null;
  }

  function closeSource() {
    abortSource();
    setSource({ phase: "idle" });
  }

  function failSource() {
    abortSource();
    setResult({ phase: "idle" });
    setSource({ phase: "unavailable" });
  }

  async function openSource(match: Passage) {
    closeSource();
    const request = new AbortController();
    sourceRequest.current = request;
    setSource({ phase: "loading" });
    const { signal } = request;
    const valid = () => sourceRequest.current === request && !signal.aborted;
    try {
      const access: unknown = await api("state", {}, undefined, signal);
      if (!valid()) return;
      if (!hasDocumentAccess(access)) return failSource();
      const document: unknown = await api("document", { id: match.doc }, undefined, signal);
      if (!valid()) return;
      const lines = validatePassageSource(match, document, workspace);
      if (!lines || !isRecord(document) || typeof document.body !== "string") return failSource();
      const listed: unknown = await api("documents", {}, undefined, signal);
      if (!valid()) return;
      if (!Array.isArray(listed) || listed.filter((row: unknown) =>
        isRecord(row) && row.id === match.doc && row.version === match.version &&
        row.name === match.name).length !== 1) return failSource();
      const confirmedAccess: unknown = await api("state", {}, undefined, signal);
      if (!valid()) return;
      if (!hasDocumentAccess(confirmedAccess)) return failSource();
      setSource({ phase: "ready", match, body: document.body, lines });
      // Bound the age of a displayed source without hidden searches or reads.
      sourceExpiry.current = window.setTimeout(() => {
        if (valid()) failSource();
      }, 30_000);
    } catch {
      if (valid()) failSource();
    }
  }

  function clear() {
    closeSource();
    current.current?.abort();
    current.current = null;
    setResult({ phase: "idle" });
  }

  useLayoutEffect(() => {
    clear();
    window.addEventListener("focus", clear);
    document.addEventListener("visibilitychange", clear);
    return () => {
      abortSource();
      current.current?.abort();
      current.current = null;
      window.removeEventListener("focus", clear);
      document.removeEventListener("visibilitychange", clear);
    };
  }, [api, workspace]);

  // If the current authorized library changes or a chosen item disappears,
  // never keep results or silently broaden the search.
  useLayoutEffect(() => {
    clear();
  }, [scopeKey]);

  async function search() {
    clear();
    if (!validQuery || (scope && !selected)) return;
    const request = new AbortController();
    current.current = request;
    setResult({ phase: "loading" });
    try {
      const payload = {
        target,
        ...(!keywords && targetAlso.trim() ? { target_also: targetAlso } : {}),
        ...(!keywords && matchAny ? { match_any: true } : {}),
        ...(selected ? { id: selected.id } : {}),
      };
      const value: unknown = await api(
        keywords ? "passage-token-search" : "passage-search", payload, undefined, request.signal,
      );
      if (request.signal.aborted || current.current !== request) return;
      if (!isMatches(value) || (selected && !value.matches.every(row =>
        row.doc === selected.id && row.name === selected.name && row.version === selected.version))) {
        setResult({ phase: "error" });
      } else {
        setResult({ phase: "ready", value });
      }
    } catch (error) {
      if (request.signal.aborted || current.current !== request) return;
      const status = (error as { status?: number })?.status;
      setResult({ phase: status === 401 || status === 403
        ? "denied" : keywords && status === 422 ? "keyword-scope" : "error" });
    } finally {
      if (current.current === request) current.current = null;
    }
  }

  return (
    <div>
      <h3>Find passages</h3>
      <p>Search for text from a procedure to find matching source lines.</p>
      {fromRecovery && <p>{!keywords && "Enter a word or exact phrase you want to find. "}Your earlier question has not been searched again. Matches are not generated answers.</p>}
      <form aria-label="Passage search" onSubmit={(event) => {
        event.preventDefault();
        void search();
      }}>
        <label>
          Search mode
          <select value={mode} onChange={(event) => {
            clear();
            setTargetAlso("");
            setMatchAny(false);
            setMode(event.target.value === "keywords" ? "keywords" : "literal");
          }}>
            <option value="literal">Literal phrases</option>
            <option value="keywords">Keywords</option>
          </select>
        </label>
        <label>
          {keywords ? "Keywords" : "Passage text"}
          <input
            type="search"
            ref={inputRef}
            required
            maxLength={keywords ? KEYWORD_LENGTH_LIMIT : 120}
            aria-describedby={keywords ? keywordHelp : undefined}
            aria-invalid={keywords && Boolean(target) && !validQuery ? true : undefined}
            value={target}
            onChange={(event) => {
              clear();
              setTarget(event.target.value);
            }}
          />
        </label>
        {keywords ? (
          <p id={keywordHelp}>
            Enter one to six words or numbers separated by spaces. Use 2–24 ASCII letters or digits
            per term and at most 96 characters total. Operators such as AND, OR and NOT are unsupported.
            Passages rank by how many distinct terms match whole words. Results are source excerpts.
          </p>
        ) : (
          <>
            <label>
              {matchAny ? "Alternative phrase" : "Also contains (optional)"}
              <input
                type="text"
                maxLength={120}
                value={targetAlso}
                onChange={(event) => {
                  clear();
                  setTargetAlso(event.target.value);
                  if (!event.target.value.trim()) setMatchAny(false);
                }}
              />
            </label>
            <label>
              <input
                type="checkbox"
                checked={matchAny}
                disabled={!targetAlso.trim()}
                onChange={(event) => {
                  clear();
                  setMatchAny(event.target.checked);
                }}
              />
              Match either phrase
            </label>
            <p>{matchAny
              ? "A passage matches if it contains either of the two literal phrases. No synonyms are generated."
              : "When an additional phrase is entered, both phrases must appear in the same stored passage."} This is not a generated answer.</p>
          </>
        )}
        <label>
          Search within
          <select value={scope} onChange={(event) => {
            clear();
            setScope(event.target.value);
          }}>
            <option value="">All documents</option>
            {scope && !selected && <option value={scope}>Unavailable document</option>}
            {choices.map(row => <option key={row.id} value={String(row.id)}>{row.name} · Version {row.version}</option>)}
          </select>
        </label>
        {scope && !selected && <p role="alert">Selected document is no longer available. Choose a search scope.</p>}
        <button type="submit" disabled={!validQuery || Boolean(scope && !selected)}>Find passages</button>
      </form>
      {result.phase === "loading" && <p role="status">Searching passages…</p>}
      {result.phase === "denied" && <p role="alert">Passage search is unavailable with your current access.</p>}
      {result.phase === "error" && <p role="alert">Could not load matching passages.</p>}
      {result.phase === "keyword-scope" && <p role="alert">Could not search this scope by keywords. Choose a document to narrow the search.</p>}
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
                <button type="button" onClick={() => void openSource(row)}>Open source</button>
              </li>
            ))}
          </ol>
        </>
      )}
      {source.phase === "loading" && <p role="status">Verifying source…</p>}
      {source.phase === "unavailable" && <p role="alert">Source could not be verified. Search again for current passages.</p>}
      {source.phase === "ready" && (
        <section aria-label="Verified passage source">
          <h4>{source.match.name}</h4>
          <p>Version {source.match.version} · {source.lines.firstLine === source.lines.lastLine
            ? `Line ${source.lines.firstLine}`
            : `Lines ${source.lines.firstLine}–${source.lines.lastLine}`}</p>
          <pre aria-label="Verified exact quotation">{source.lines.quote}</pre>
          <h5>Original document text</h5>
          <pre aria-label="Original document text">{source.body}</pre>
          <button type="button" onClick={closeSource}>Close source</button>
          <p>This view closes after 30 seconds or when your search changes.</p>
        </section>
      )}
    </div>
  );
}
