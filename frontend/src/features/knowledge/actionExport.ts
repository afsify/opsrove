export const ACTION_STATUSES = { open: "Open", doing: "In progress", done: "Done" } as const;
export type ActionStatus = keyof typeof ACTION_STATUSES;

type FilterableAction = { title: string; description: string; status: string };
type ExportAction = FilterableAction & { id: number; assignee: string | null };

const MAX_ROWS = 500;
const MAX_FIELD_LENGTH = 2000;
const MAX_BYTES = 4 * 1024 * 1024;
const FILE_NAME = "opsrove-actions.csv";

export function filterActions<T extends FilterableAction>(rows: T[], search: string, status: string) {
  const query = search.trim().toLowerCase();
  return rows.filter((row) =>
    (status === "all" || row.status === status) &&
    (row.title.toLowerCase().includes(query) || row.description.toLowerCase().includes(query)),
  );
}

export function isActionExportList(value: unknown): value is ExportAction[] {
  return Array.isArray(value) && value.every((row) =>
    row && Number.isSafeInteger(row.id) && row.id > 0 &&
    typeof row.title === "string" && typeof row.description === "string" &&
    typeof row.status === "string" && Object.hasOwn(ACTION_STATUSES, row.status) &&
    (row.assignee === null || typeof row.assignee === "string"),
  );
}

export function sameExportActions(before: ExportAction[], after: ExportAction[]) {
  return before.length === after.length && before.every((row, index) => {
    const fresh = after[index];
    return row.id === fresh.id && row.title === fresh.title &&
      row.description === fresh.description && row.status === fresh.status &&
      row.assignee === fresh.assignee;
  });
}

function csvCell(value: string) {
  if (value.length > MAX_FIELD_LENGTH) throw new Error("An action field is too long to export.");
  // Guard formula prefixes even after whitespace and invisible formatting.
  const formula = /^[\p{White_Space}\p{Cc}\p{Cf}]*[=+@\t\r\n＝＋＠−－-]/u;
  const safe = formula.test(value) ? "'" + value : value;
  return '"' + safe.replaceAll('"', '""') + '"';
}

export function actionsCsv(rows: ExportAction[]) {
  if (!rows.length) throw new Error("There are no matching actions to export.");
  if (rows.length > MAX_ROWS) throw new Error("Refine the filters to export 500 actions or fewer.");
  const encoder = new TextEncoder();
  const lines = ['"Title","Description","Status","Assignee"\r\n'];
  let bytes = encoder.encode(lines[0]).byteLength;
  for (const row of rows) {
    const line = [row.title, row.description, row.status, row.assignee ?? ""].map(csvCell).join(",") + "\r\n";
    bytes += encoder.encode(line).byteLength;
    if (bytes > MAX_BYTES) throw new Error("Refine the filters to export less than 4 MiB.");
    lines.push(line);
  }
  return lines.join("");
}

export function downloadActionsCsv(rows: ExportAction[]) {
  const url = URL.createObjectURL(new Blob([actionsCsv(rows)], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  try {
    link.href = url;
    link.download = FILE_NAME;
    document.body.append(link);
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}
