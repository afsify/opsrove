import {
  useState,
  useEffect,
  useRef,
  useLayoutEffect,
  useCallback,
} from "react";
import { EvidencePanel } from "./EvidencePanel";
import { PassageSearch } from "./PassageSearch";
import { SuggestedQuestions } from "./SuggestedQuestions";
import {
  ACTION_STATUSES,
  downloadActionsCsv,
  filterActions,
  isActionExportList,
  sameExportActions,
  type ActionStatus,
} from "./actionExport";
import type { EvidenceActionDraft, Tools } from "../platform/Workspace";
type Answer = {
  answer: string | null;
  citation?: number;
  citations?: number[];
};
type Search =
  | { phase: "idle" | "loading" | "denied" }
  | { phase: "error"; retryable: boolean }
  | { phase: "result"; answer: Answer; question: string | null };

type DocumentTarget = "library" | "upload" | "passages";

// Match names only, against the current workspace's already authorized rows.
function matchesDocumentName(name: string, filter: string) {
  return name.toLowerCase().includes(filter.trim().toLowerCase());
}

export function Knowledge({
  api,
  run,
  tab,
  workspace,
  busy,
  accessRole,
  levels,
  question,
  setQuestion,
  clearRecovery,
  rememberAbstention,
  recoveryCheckpoint,
  restoredAbstention,
  documentTarget,
  openDocuments,
  chooseDocumentQuestion,
  focusQuestion,
  createActionDraft,
  actionDraft,
  verifyActionDraft,
  discardActionDraft,
}: Tools & {
  tab: string;
  workspace: string;
  busy: boolean;
  accessRole: string;
  levels: Record<string, number>;
  question: string;
  setQuestion: (question: string) => void;
  clearRecovery: () => void;
  rememberAbstention: (question: string, checkpoint: string) => void;
  recoveryCheckpoint: (signal: AbortSignal) => Promise<string | undefined>;
  restoredAbstention: boolean;
  documentTarget: DocumentTarget | null;
  openDocuments: (target: DocumentTarget) => void;
  chooseDocumentQuestion: (question: string) => void;
  focusQuestion: boolean;
  createActionDraft?: (id: number, signal: AbortSignal) => Promise<void>;
  actionDraft: EvidenceActionDraft | null;
  verifyActionDraft: (draft: EvidenceActionDraft, signal: AbortSignal) => Promise<void>;
  discardActionDraft: () => void;
}) {
  const [rows, R] = useState<any[]>([]),
    [people, P] = useState<any[]>([]),
    [detail, D] = useState<any>(),
    [edit, X] = useState<any>({});
  const [examplesRevision, setExamplesRevision] = useState(0);
  const [passageRevision, setPassageRevision] = useState(0);
  const [citationId, setCitationId] = useState<number | null>(null);
  const [answerEvidence, setAnswerEvidence] = useState(false);
  const draftLifetime = useRef<AbortController | null>(null);
  const citationTrigger = useRef<HTMLElement | null>(null);
  const questionInput = useRef<HTMLInputElement>(null);
  const uploadInput = useRef<HTMLInputElement>(null);
  const preparationGuide = useRef<HTMLDetailsElement>(null);
  const libraryHeading = useRef<HTMLHeadingElement>(null);
  const librarySearch = useRef<HTMLInputElement>(null);
  const passageInput = useRef<HTMLInputElement>(null);
  const recoveryFocus = useRef(documentTarget === "passages" ? {
    api, workspace, accessRole, module: levels.module, docs: levels.docs,
  } : null);
  const [documentFilter, setDocumentFilter] = useState("");
  const [libraryLoaded, setLibraryLoaded] = useState(false);
  const [actionSearch, setActionSearch] = useState("");
  const [actionStatus, setActionStatus] = useState("all");
  const [actionsLoaded, setActionsLoaded] = useState(false);
  const [exportMessage, setExportMessage] = useState("");
  const exportRequest = useRef<AbortController | null>(null);
  const actionSearchInput = useRef<HTMLInputElement>(null);
  const actionStatusInput = useRef<HTMLSelectElement>(null);
  const focusActionStatus = useRef(false);
  const documentPreview = useRef<{
    id: number;
    controller: AbortController;
  } | null>(null);
  const askRequest = useRef<AbortController | null>(null);
  const [search, setSearch] = useState<Search>({ phase: "idle" });
  const answer =
    search.phase === "result"
      ? search.answer
      : restoredAbstention
        ? { answer: null }
        : null;
  const invalidateAbstention = useCallback(() => {
    clearRecovery();
    setSearch((current) =>
      current.phase === "result" && current.answer.answer === null
        ? { phase: "idle" }
        : current,
    );
  }, [clearRecovery]);
  const docsLevel = Math.min(levels.module || 0, levels.docs || 0);
  const [suggestionsDenied, setSuggestionsDenied] = useState(false);
  const level = Math.min(
    levels.module || 0,
    levels[tab === "documents" ? "docs" : tab] || 0,
  );
  const load = async () => {
    if (level && tab !== "qa") {
      const result = await api(tab);
      if (tab === "documents") {
        const selected = documentPreview.current;
        if (selected && !result.some((row: { id: number }) => row.id === selected.id)) {
          clearDocumentPreview();
        }
        setLibraryLoaded(true);
      }
      R(result);
      if (tab === "actions") {
        setActionsLoaded(true);
        P(await api("people"));
      }
    }
  };
  useLayoutEffect(
    () => () => {
      askRequest.current?.abort();
      documentPreview.current?.controller.abort();
    },
    [],
  );
  useLayoutEffect(() => {
    if (!actionDraft) return;
    const controller = new AbortController();
    draftLifetime.current = controller;
    function recheck() {
      if (!actionDraft || controller.signal.aborted) return;
      void verifyActionDraft(actionDraft, controller.signal).catch(() => {
        if (!controller.signal.aborted) {
          controller.abort();
          discardActionDraft();
        }
      });
    }
    window.addEventListener("focus", recheck);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") recheck();
    }, 30_000);
    return () => {
      controller.abort();
      draftLifetime.current = null;
      window.clearInterval(timer);
      window.removeEventListener("focus", recheck);
    };
  }, [actionDraft, verifyActionDraft, discardActionDraft]);
  useLayoutEffect(() => {
    if (tab === "qa" && focusQuestion) questionInput.current?.focus();
  }, [tab, focusQuestion]);
  useLayoutEffect(
    () => () => exportRequest.current?.abort(),
    [api, level, tab],
  );
  useLayoutEffect(() => {
    if (tab === "actions" && edit.id && focusActionStatus.current) {
      focusActionStatus.current = false;
      actionStatusInput.current?.focus();
    }
  }, [tab, edit]);
  useEffect(() => {
    if (tab === "qa") return;
    run(async () => {
      await load();
      if (documentTarget && documentTarget !== "passages")
        requestAnimationFrame(() => {
          if (documentTarget === "upload" && docsLevel >= 2)
            uploadInput.current?.focus();
          else libraryHeading.current?.focus();
        });
    });
  }, []);
  // run() disables the enclosing fieldset until its final busy=false commit.
  // A frame scheduled from the load callback can precede that commit and lose
  // focus. The explicit recovery intent is one-shot and identity/grant-bound.
  useLayoutEffect(() => {
    const intent = recoveryFocus.current;
    if (!intent) return;
    if (tab !== "documents" || documentTarget !== "passages" || docsLevel < 1 ||
        intent.api !== api || intent.workspace !== workspace ||
        intent.accessRole !== accessRole || intent.module !== levels.module ||
        intent.docs !== levels.docs) {
      recoveryFocus.current = null;
      return;
    }
    const input = passageInput.current;
    if (!libraryLoaded || busy || !input || input.matches(":disabled")) return;
    recoveryFocus.current = null;
    input.focus();
  }, [tab, documentTarget, docsLevel, api, workspace, accessRole,
      levels.module, levels.docs, libraryLoaded, busy]);

  async function ask() {
    if (askRequest.current) return;
    const request = new AbortController();
    askRequest.current = request;
    clearRecovery();
    setSearch({ phase: "loading" });
    setCitationId(null);
    try {
      // A failed checkpoint only prevents reuse. The ask endpoint still decides
      // whether the explicit question may be answered.
      const checkpoint = await recoveryCheckpoint(request.signal).catch(
        () => undefined,
      );
      request.signal.throwIfAborted();
      const result: Answer = await api(
        "ask",
        { question },
        undefined,
        request.signal,
      );
      if (!request.signal.aborted) {
        if (result.answer !== null && typeof result.answer !== "string")
          throw new Error("Invalid answer response");
        if (result.answer === null && checkpoint)
          rememberAbstention(question, checkpoint);
        setSuggestionsDenied(false);
        setSearch({ phase: "result", answer: result, question });
      }
    } catch (error) {
      if (!request.signal.aborted) {
        const status = (error as { status?: number }).status;
        if (status === 403 || status === 401) {
          setSuggestionsDenied(true);
          setSearch({ phase: "denied" });
        } else {
          setSearch({
            phase: "error",
            retryable: !status || status >= 500 || status === 429,
          });
        }
      }
    } finally {
      if (askRequest.current === request) askRequest.current = null;
    }
  }
  function changeQuestion(next: string) {
    if (next === question) return;
    if (askRequest.current) {
      askRequest.current.abort();
      askRequest.current = null;
    }
    if (answer?.answer === null || search.phase === "loading")
      setSearch({ phase: "idle" });
    else if (search.phase === "result")
      setSearch({ ...search, question: null });
    setQuestion(next);
  }

  function clearDocumentPreview() {
    documentPreview.current?.controller.abort();
    documentPreview.current = null;
    D(null);
  }

  function changeDocumentFilter(next: string) {
    const selected = documentPreview.current;
    if (
      selected &&
      !rows.some(
        (row) => row.id === selected.id && matchesDocumentName(row.name, next),
      )
    ) {
      clearDocumentPreview();
    }
    setDocumentFilter(next);
  }

  function selectDocument(id: number) {
    clearDocumentPreview();
    const request = { id, controller: new AbortController() };
    documentPreview.current = request;
    const { signal } = request.controller;
    run(async () => {
      try {
        const selected = await api("document", { id }, undefined, signal);
        if (!signal.aborted && documentPreview.current === request) D(selected);
      } catch (error) {
        if (!signal.aborted) throw error;
      }
    });
  }

  if (!level) return <p>Access is disabled for this area.</p>;
  const remove = (id: number) =>
    run(async () => {
      if (confirm("Permanently delete this item?")) {
        if (tab === "documents") {
          clearRecovery();
          setPassageRevision((revision) => revision + 1);
        }
        try {
          await api(tab === "actions" ? "drop" : "remove", { id });
          if (documentPreview.current?.id === id) clearDocumentPreview();
          X({});
          await load();
        } finally {
          if (tab === "documents") setPassageRevision((revision) => revision + 1);
        }
      }
    });
  function openEvidence(id: number, trigger: HTMLElement | null, fromAnswer = false) {
    citationTrigger.current = trigger;
    setAnswerEvidence(fromAnswer);
    setCitationId(id);
  }
  function closeEvidence() {
    setCitationId(null);
    citationTrigger.current?.focus();
  }
  const cite = (id: number) => (
    <button
      key={id}
      className="inline-citation"
      type="button"
      aria-label={`Open source [${id}]`}
      onClick={(event) => openEvidence(id, event.currentTarget, tab === "qa")}
    >
      [{id}]
    </button>
  );
  const source = citationId !== null && (
    <EvidencePanel
      key={citationId}
      api={api}
      id={citationId}
      close={closeEvidence}
      createActionDraft={
        tab === "qa" && answerEvidence && search.phase === "result" &&
        search.question === question ? createActionDraft : undefined
      }
    />
  );
  const citations: number[] = answer?.answer
    ? [
        ...new Set<number>(
          answer.citations ?? (answer.citation ? [answer.citation] : []),
        ),
      ]
    : [];
  const markers = citations.map((id) => ` [${id}]`).join("");
  const answerText =
    answer?.answer?.endsWith(markers) && markers
      ? answer.answer.slice(0, -markers.length)
      : answer?.answer;
  if (tab === "qa")
    return (
      <article>
        <h2>Ask your documents</h2>
        <p>
          Use “What is the …?” for an explicit clock time, duration, or count limit.
          Requires document view access.
        </p>
        <p>For a routine prerequisite, use an explicit source line such as “The room handover prerequisite is completion of the inventory check.” Ask “What is the room handover prerequisite?”</p>
        <p>For a routine acknowledgement record, a source may state “The room handover required acknowledgement is a handover log entry.” Ask “What is the room handover required acknowledgement?” This does not verify that anyone acknowledged the handover.</p>
        {level >= 2 && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void ask();
            }}
          >
            <p id="sop-question-hint">
              Use the exact label from your SOP. For example, “What is the
              visitor badge limit?” Knowledge needs one unambiguous source line.
            </p>
            <input
              required
              name="question"
              aria-label="Question"
              aria-describedby="sop-question-hint"
              ref={questionInput}
              value={question}
              onChange={(event) => changeQuestion(event.target.value)}
            />
            <button disabled={search.phase === "loading"}>Find evidence</button>
          </form>
        )}
        {level >= 2 && docsLevel >= 1 && !suggestionsDenied && (
          <details aria-label="Fictional question examples">
            <summary>Question wording examples</summary>
            <p>These fictional examples illustrate supported wording, not facts or answers from your documents. Replace the subject with the exact text in your SOP. No question is sent until you submit Find evidence.</p>
            <ul>
              <li><b>Responsible role:</b> <q>Which role is responsible for the parcel review?</q> Source label: parcel review responsible role.</li>
              <li><b>Clock deadline:</b> <q>By what time is the label review due?</q> Source label: label review deadline, with a clock time.</li>
              <li><b>Physical capacity:</b> <q>How many boxes can the parcel shelf hold?</q> Source label: parcel shelf capacity, with an explicit count in boxes.</li>
              <li><b>Inspection frequency:</b> <q>How often should the paper tray be inspected?</q> Source label: paper tray inspection interval, with a duration in days, hours or minutes.</li>
            </ul>
            <p>Only one unambiguous, current source supports an answer. If evidence is missing or conflicting, edit your question or find matching passages.</p>
          </details>
        )}
        {search.phase === "loading" && (
          <p role="status">Searching your documents…</p>
        )}
        {search.phase === "denied" && (
          <p role="alert">
            Knowledge search is unavailable with your current access.
          </p>
        )}
        {search.phase === "error" && (
          <div className="question-recovery">
            <p role="alert">
              Could not search your documents. Your question is still here.
            </p>
            {search.retryable && (
              <button
                type="button"
                onClick={() => questionInput.current?.form?.requestSubmit()}
              >
                Retry search
              </button>
            )}
          </div>
        )}
        {answer?.answer === null && (
          <div className="question-recovery">
            <h3>Insufficient evidence</h3>
            <p role="status">
              {restoredAbstention
                ? "Your previous search found insufficient evidence. No new search was run."
                : "OpsRove couldn't find enough supporting evidence in your organization's available documents."}
            </p>
            <div className="question-recovery-actions">
              <button
                type="button"
                onClick={() => questionInput.current?.focus()}
              >
                Edit question
              </button>
              {docsLevel >= 1 && (
                <>
                  <button type="button" onClick={() => openDocuments("library")}>
                    Browse documents
                  </button>
                  <button type="button" onClick={() => openDocuments("passages")}>
                    Find matching passages
                  </button>
                </>
              )}
              {docsLevel >= 2 && (
                <button type="button" onClick={() => openDocuments("upload")}>
                  Upload a document
                </button>
              )}
            </div>
            {docsLevel >= 1 && (
              <p>Try matching a word or exact phrase from the procedure, instead of asking a question. Matching passages are not answers.</p>
            )}
            {docsLevel < 2 && (
              <p>
                Ask your document administrator to add the relevant material.
              </p>
            )}
          </div>
        )}
        {level >= 2 && docsLevel >= 1 && !suggestionsDenied && (
          <SuggestedQuestions
            api={api}
            recovery={answer?.answer === null}
            onDenied={invalidateAbstention}
            choose={(suggestion) => {
              changeQuestion(suggestion);
              questionInput.current?.focus();
            }}
          />
        )}
        {answer?.answer && (
          <h3>
            {answerText} {citations.map(cite)}
          </h3>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const id = Number(new FormData(e.currentTarget).get("id"));
            openEvidence(id, e.currentTarget.querySelector("button"));
          }}
        >
          <input
            required
            type="number"
            name="id"
            placeholder="Citation number"
          />
          <button>View citation</button>
        </form>
        {source}
      </article>
    );
  function openPreparationGuide() {
    const guide = preparationGuide.current;
    if (!guide) return;
    guide.open = true;
    guide.querySelector("summary")?.focus();
  }

  if (tab === "documents") {
    const visibleRows = rows.filter((row) => matchesDocumentName(row.name, documentFilter));
    const selectedRow = detail && visibleRows.find((row) => row.id === detail.id);
    return (
      <section>
        <article>
          <h2 ref={libraryHeading} tabIndex={-1}>
            Library · {rows.length}
          </h2>
          <label>
            Filter documents by name
            <input
              ref={librarySearch}
              type="search"
              value={documentFilter}
              onChange={(event) => changeDocumentFilter(event.target.value)}
            />
          </label>
          {documentFilter && (
            <button
              type="button"
              onClick={() => {
                changeDocumentFilter("");
                librarySearch.current?.focus();
              }}
            >
              Clear filter
            </button>
          )}
          {libraryLoaded && (documentFilter.trim() || rows.length === 0) && (
            <p role="status">
              {rows.length === 0
                ? "No documents in this workspace."
                : visibleRows.length === 0
                  ? "No documents match this name."
                  : `${visibleRows.length} of ${rows.length} documents`}
            </p>
          )}
          {level >= 2 && (
            <label>
              Upload .txt or .md
              <input
                ref={uploadInput}
                type="file"
                accept=".txt,.md"
                onChange={(e) => {
                  const file = e.target.files?.[0];
                  e.target.value = "";
                  if (file)
                    run(async () => {
                      clearRecovery();
                      setPassageRevision((revision) => revision + 1);
                      try {
                        await api("upload", {}, file);
                        await load();
                      } finally {
                        setExamplesRevision((revision) => revision + 1);
                        setPassageRevision((revision) => revision + 1);
                      }
                    });
                }}
              />
            </label>
          )}
          {level >= 2 && (
            <details ref={preparationGuide}>
              <summary>Prepare a document for Knowledge</summary>
              <p>
                Save your SOP as UTF-8 plain text (.txt) or Markdown (.md). Keep
                each fact on one line and use distinct labels. Clock times and
                durations can use a label and colon. The examples below also
                show supported complete sentences for a start time, an
                inspection interval, and a count limit.
              </p>
              <pre aria-label="Fictional hotel SOP example">
                <code>{`# Lantern Cove Hotel - Breakfast
Breakfast service start time: 06:45.
Breakfast setup lead time: 30 minutes.
The reception shift start time is 08:00.
The equipment inspection interval is 7 days.
The visitor badge limit is 12 badges.`}</code>
              </pre>
              <p>
                For a count sentence, use a named limit or capacity and a positive
                whole number of badges, items, packages, boxes, or visitors.
                Ask using the exact label. A table or conditional rule may
                leave Knowledge without a verifiable source line.
              </p>
              <p>
                If you have Q&amp;A access, open the uploaded file and look for
                <b> Example questions from this document</b>.
              </p>
            </details>
          )}
          {docsLevel >= 1 && (
            <PassageSearch
              key={`${levels.module}:${levels.docs}:${passageRevision}`}
              api={api}
              workspace={workspace}
              documents={rows}
              inputRef={passageInput}
              fromRecovery={documentTarget === "passages"}
            />
          )}
          {visibleRows.map((r) => (
            <div className="row" key={r.id}>
              <button onClick={() => selectDocument(r.id)}>
                {r.name}
              </button>
              {r.bytes} B{" "}
              {level === 3 && (
                <button onClick={() => remove(r.id)}>Delete</button>
              )}
            </div>
          ))}
        </article>
        <article>
          <h2>{selectedRow?.name || "Source preview"}</h2>
          {selectedRow && (
            <p>Version {selectedRow.version} · {selectedRow.bytes} B</p>
          )}
          <pre>
            {(selectedRow && detail.body) ||
              "Select a file or upload the matching policy from samples."}
          </pre>
          {selectedRow && Math.min(levels.module || 0, levels.qa || 0) >= 2 && (
            <SuggestedQuestions
              key={`${detail.id}:${examplesRevision}`}
              api={api}
              documentId={detail.id}
              choose={chooseDocumentQuestion}
              onOpenPreparationGuide={
                docsLevel >= 2 ? openPreparationGuide : undefined
              }
            />
          )}
        </article>
      </section>
    );
  }
  const actionFiltersActive = actionStatus !== "all" || actionSearch !== "";
  const visibleActions = filterActions(rows, actionSearch, actionStatus);

  function exportActions() {
    if (!level || !actionsLoaded || !visibleActions.length || exportRequest.current) return;
    const request = new AbortController();
    exportRequest.current = request;
    setExportMessage("");
    run(async () => {
      try {
        // The existing list endpoint checks session, membership and read grants.
        // Re-read before downloading, then require the visible rows to still agree.
        const fresh: unknown = await api("actions", {}, undefined, request.signal);
        if (request.signal.aborted) return;
        if (!isActionExportList(fresh)) throw new Error("The action list could not be verified.");
        const filtered = filterActions(fresh, actionSearch, actionStatus);
        R(fresh);
        if (!sameExportActions(visibleActions, filtered)) {
          setExportMessage("Actions changed. Review the updated list before downloading.");
          return;
        }
        downloadActionsCsv(filtered);
        setExportMessage(`Download started for ${filtered.length} ${filtered.length === 1 ? "action" : "actions"}.`);
      } catch (error) {
        if (request.signal.aborted) return;
        const status = (error as { status?: number }).status;
        if (status === 401 || status === 403) {
          R([]);
          setActionsLoaded(false);
          throw new Error("Action access could not be verified. No file was downloaded.");
        }
        throw error;
      } finally {
        if (exportRequest.current === request) exportRequest.current = null;
      }
    });
  }
  return (
    <section>
      <article>
        <h2>Manual actions · {rows.length}</h2>
        <div className="row">
          <label>
            Search actions
            <input
              ref={actionSearchInput}
              type="search"
              value={actionSearch}
              onChange={(event) => {
                setExportMessage("");
                setActionSearch(event.target.value);
              }}
            />
          </label>
          <label>
            Filter by status
            <select value={actionStatus} onChange={(event) => {
              setExportMessage("");
              setActionStatus(event.target.value);
            }}>
              <option value="all">All statuses</option>
              {Object.entries(ACTION_STATUSES).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          {actionFiltersActive && (
            <button type="button" onClick={() => {
              setActionSearch("");
              setActionStatus("all");
              setExportMessage("");
              actionSearchInput.current?.focus();
            }}>
              Clear action filters
            </button>
          )}
          <button type="button" disabled={!actionsLoaded || !visibleActions.length} onClick={exportActions}>
            Download filtered actions CSV
          </button>
        </div>
        {exportMessage && <p role="status">{exportMessage}</p>}
        {actionsLoaded && (actionFiltersActive || rows.length === 0) && (
          <p role="status">
            {rows.length === 0
              ? "No actions in this workspace."
              : visibleActions.length === 0
                ? "No actions match your filters."
                : `${visibleActions.length} of ${rows.length} actions`}
          </p>
        )}
        {visibleActions.map((r) => (
          <div key={r.id}>
            <h3>{r.title}</h3>
            <p>{r.description}</p>
            <p>{ACTION_STATUSES[r.status as ActionStatus] ?? r.status} / {r.assignee || "Unassigned"}</p>
            <div className="row">
              {r.citation && cite(r.citation)}
              {level >= 2 && (
                <button onClick={() => {
                  discardActionDraft();
                  X(r);
                }}>Edit</button>
              )}
              {level >= 2 && (
                <button
                  type="button"
                  aria-label={`Change status for ${r.title}`}
                  disabled={!!actionDraft || !!edit.id}
                  onClick={() => {
                    focusActionStatus.current = true;
                    X(r);
                  }}
                >
                  Change status
                </button>
              )}
              {level === 3 && (
                <button onClick={() => remove(r.id)}>Delete</button>
              )}
            </div>
          </div>
        ))}
        {source}
      </article>
      {level >= 2 && (
        <article>
          <h2>{actionDraft ? "Action draft" : edit.id ? "Edit action" : "New action"}</h2>
          {actionDraft && <p>From verified source [{actionDraft.citation}]. Fill in the work and save when ready.</p>}
          <form
            key={actionDraft ? `evidence:${actionDraft.citation}` : edit.id || 0}
            onSubmit={(e) => {
              e.preventDefault();
              const f = e.currentTarget,
                d = Object.fromEntries(new FormData(f));
              run(async () => {
                const signal = actionDraft ? draftLifetime.current?.signal : undefined;
                if (actionDraft) {
                  if (!signal || signal.aborted) return;
                  try {
                    await verifyActionDraft(actionDraft, signal);
                    signal.throwIfAborted();
                  } catch {
                    if (signal.aborted) return;
                    discardActionDraft();
                    throw new Error("Action draft could not be verified. Open the source again.");
                  }
                }
                try {
                  await api("save", {
                    ...d,
                    id: edit.id || 0,
                    citation: actionDraft?.citation ?? (Number(d.citation) || null),
                    assignee: d.assignee || null,
                  }, undefined, signal);
                } catch (error) {
                  if (signal?.aborted) return;
                  const status = (error as { status?: number }).status;
                  if (actionDraft && (status === 401 || status === 403 || status === 404))
                    discardActionDraft();
                  throw error;
                }
                f.reset();
                X({});
                if (actionDraft) discardActionDraft();
                await load();
              });
            }}
          >
            <input
              name="title"
              required
              placeholder="Title"
              defaultValue={edit.title}
            />
            <textarea
              name="description"
              required
              placeholder="Describe the work"
              defaultValue={edit.description}
            />
            <select ref={actionStatusInput} aria-label="Action status" name="status" defaultValue={edit.status}>
              {Object.entries(ACTION_STATUSES).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
            <select name="assignee" defaultValue={edit.assignee || ""}>
              <option value="">Unassigned</option>
              {people.map((p) => (
                <option key={p.person}>{p.person}</option>
              ))}
            </select>
            <input
              type="number"
              min="1"
              name="citation"
              placeholder="Citation number (optional)"
              aria-label={actionDraft ? "Source citation" : undefined}
              readOnly={!!actionDraft}
              defaultValue={actionDraft?.citation ?? edit.citation}
            />
            <button>Save action</button>
            {edit.id && (
              <button type="button" onClick={() => X({})}>
                Cancel
              </button>
            )}
            {actionDraft && (
              <button type="button" onClick={discardActionDraft}>Discard draft</button>
            )}
          </form>
        </article>
      )}
    </section>
  );
}
