function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function positiveInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value > 0;
}

// The caller must supply a fresh, authorized document read for the current
// workspace and discard it if the access or request identity has changed.
export function validatePassageSource(match: unknown, document: unknown, workspace: string) {
  if (
    !record(match) || !record(document) || !workspace || document.org !== workspace ||
    !positiveInteger(match.doc) || document.id !== match.doc ||
    !positiveInteger(match.version) || document.version !== match.version ||
    typeof match.name !== "string" || !match.name || document.name !== match.name ||
    typeof document.body !== "string" ||
    typeof match.quote !== "string" || !match.quote.trim() ||
    !positiveInteger(match.first_line) || !positiveInteger(match.last_line) ||
    match.last_line < match.first_line
  ) return null;

  // Mirror Python's splitlines(), including CRLF and no phantom last line.
  const lines = document.body.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/);
  if (lines[lines.length - 1] === "") lines.pop();
  if (match.last_line > lines.length) return null;
  const quote = lines.slice(match.first_line - 1, match.last_line).join("\n");
  if (quote !== match.quote) return null;
  return { firstLine: match.first_line, lastLine: match.last_line, quote };
}
