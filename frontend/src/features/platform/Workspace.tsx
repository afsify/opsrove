import {
  useState,
  useEffect,
  useRef,
  useLayoutEffect,
  useCallback,
} from "react";
import { Knowledge } from "../knowledge/Knowledge";
export type Tools = {
  api: (
    op: string,
    data?: object,
    file?: File,
    signal?: AbortSignal,
  ) => Promise<any>;
  run: (task: () => Promise<unknown>) => void;
};
type WorkspaceAccess = {
  role: string;
  live: boolean;
  subscribed: boolean;
  levels: Record<string, number>;
};
export type EvidenceActionDraft = { citation: number; access: string };

function actionDraftAccess(state: WorkspaceAccess | undefined) {
  if (!state?.live || !state.subscribed) return;
  const { module, docs, qa, actions } = state.levels;
  if (![module, docs, qa, actions].every(Number.isInteger) ||
      Math.min(module, docs, qa) < 1 || Math.min(module, actions) < 2) return;
  return JSON.stringify([state.role, module, docs, qa, actions]);
}

function recoveryAccess(state: WorkspaceAccess) {
  const { role, live, subscribed, levels } = state;
  if (
    !live ||
    !subscribed ||
    Math.min(levels.module, levels.qa) < 2 ||
    Math.min(levels.module, levels.docs) < 1 ||
    !["module", "qa", "docs", "actions"].every((area) =>
      Number.isInteger(levels[area]),
    )
  )
    return;
  return JSON.stringify([
    role,
    levels.module,
    levels.qa,
    levels.docs,
    levels.actions,
  ]);
}

export function Workspace({ api, run, user, workspace, busy }: Tools & { user: any; workspace: string; busy: boolean }) {
  const [state, S] = useState<any>(),
    [tab, T] = useState("documents"),
    [staff, F] = useState<any[]>([]);
  const [question, setQuestion] = useState("What is the dispatch deadline?");
  const [focusQuestion, setFocusQuestion] = useState(false);
  const recovery = useRef<{ question: string; checkpoint: string } | null>(
    null,
  );
  const recheck = useRef<AbortController | null>(null);
  const [restoredAbstention, setRestoredAbstention] = useState(false);
  const [documentTarget, setDocumentTarget] = useState<
    "library" | "upload" | "passages" | null
  >(null);
  const [actionDraft, setActionDraft] = useState<EvidenceActionDraft | null>(null);
  const draftAccess = actionDraftAccess(state);
  const discardActionDraft = useCallback(() => setActionDraft(null), []);
  useLayoutEffect(() => {
    if (actionDraft && actionDraft.access !== draftAccess) discardActionDraft();
  }, [actionDraft, draftAccess, discardActionDraft]);
  useLayoutEffect(() => () => recheck.current?.abort(), []);

  const verifyActionDraft = useCallback(async (
    draft: EvidenceActionDraft, signal: AbortSignal,
  ) => {
    const current: WorkspaceAccess = await api("state", {}, undefined, signal);
    if (actionDraftAccess(current) !== draft.access)
      throw new Error("Action draft access changed.");
    await api("citation", { id: draft.citation, include_context: true }, undefined, signal);
    signal.throwIfAborted();
  }, [api]);

  async function createActionDraft(citation: number, signal: AbortSignal) {
    if (!draftAccess || tab !== "qa") throw new Error("Action draft is unavailable.");
    const draft = { citation, access: draftAccess };
    await verifyActionDraft(draft, signal);
    signal.throwIfAborted();
    clearRecovery();
    setDocumentTarget(null);
    setFocusQuestion(false);
    setActionDraft(draft);
    T("actions");
  }

  async function recoveryCheckpoint(
    signal: AbortSignal,
    refreshAccess = false,
  ) {
    // The existing POST API checks the session cookie against this workspace's
    // session-specific CSRF token, then revalidates active membership and grants.
    const current: WorkspaceAccess = await api(
      "state",
      {},
      undefined,
      signal,
    ).catch((error) => {
      if (refreshAccess && !signal.aborted && error.status === 403)
        S(undefined);
      throw error;
    });
    if (refreshAccess) S(current);
    const access = recoveryAccess(current);
    if (!access) return;
    const documents: { id: number; version: number }[] = await api(
      "documents",
      {},
      undefined,
      signal,
    );
    if (
      !documents.every(
        ({ id, version }) =>
          Number.isSafeInteger(id) && Number.isSafeInteger(version),
      )
    )
      return;
    return JSON.stringify([
      access,
      documents.map(({ id, version }) => [id, version]),
    ]);
  }

  const clearRecovery = useCallback(() => {
    recovery.current = null;
    setRestoredAbstention(false);
  }, []);

  function changeQuestion(next: string) {
    if (next !== question) clearRecovery();
    setQuestion(next);
  }

  function rememberAbstention(submitted: string, checkpoint: string) {
    recovery.current = { question: submitted, checkpoint };
  }

  function selectTab(next: string) {
    if (next === tab || recheck.current) return;
    discardActionDraft();
    setDocumentTarget(null);
    setFocusQuestion(false);
    setRestoredAbstention(false);
    const saved = recovery.current;
    if (tab === "documents" && next === "qa" && saved?.question === question) {
      const request = new AbortController();
      recheck.current = request;
      run(async () => {
        try {
          const current = await recoveryCheckpoint(request.signal, true);
          if (
            !request.signal.aborted &&
            recovery.current === saved &&
            current === saved.checkpoint
          ) {
            setRestoredAbstention(true);
          } else {
            clearRecovery();
          }
        } catch (error) {
          if (request.signal.aborted) return;
          clearRecovery();
          if ((error as { status?: number }).status === 403) throw error;
        } finally {
          if (recheck.current === request) recheck.current = null;
          if (!request.signal.aborted) T(next);
        }
      });
      return;
    }
    if (tab !== "qa" || next !== "documents") clearRecovery();
    T(next);
    if (next === "staff") run(load);
  }

  function openDocuments(target: "library" | "upload" | "passages") {
    setDocumentTarget(target);
    setFocusQuestion(false);
    setRestoredAbstention(false);
    T("documents");
  }
  function chooseDocumentQuestion(next: string) {
    clearRecovery();
    setDocumentTarget(null);
    setQuestion(next);
    setFocusQuestion(true);
    T("qa");
  }
  const refresh = async () =>
    S(await api(user.operator ? "overview" : "state"));
  useEffect(() => void run(refresh), []);
  if (!state) return null;
  if (user.operator)
    return (
      <>
        <h1>Platform</h1>
        <div className="grid">
          {["users", "orgs", "modules", "subscriptions"].map((k) => (
            <article key={k}>
              <h2>{k}</h2>
              {state[k].map((r: any) => (
                <div className="row" key={r.id}>
                  {r.id}
                  <button
                    disabled={r.id === user.name}
                    onClick={() =>
                      run(async () => {
                        await api(k, { target: r.id, active: !r.active });
                        await refresh();
                      })
                    }
                  >
                    {r.active ? "Suspend" : "Enable"}
                  </button>
                </div>
              ))}
            </article>
          ))}
        </div>
        <h2>Recent activity</h2>
        {state.audit.map((r: any, i: number) => (
          <div className="row" key={i}>
            {r.at} · {r.actor} / {r.org} / {r.operation}
          </div>
        ))}
      </>
    );
  const load = async () => F(await api("staff"));
  function change(op: string, data: object) {
    run(async () => {
      await api(op, data);
      await load();
    });
  }
  const manager =
    state.levels.module === 3 && ["owner", "admin"].includes(state.role);
  const canUse = (area: string, minimum: number) =>
    Math.min(state.levels.module || 0, state.levels[area] || 0) >= minimum;
  return (
    <>
      <small>KNOWLEDGE / {state.role}</small>
      <h1>Team workspace</h1>
      {!state.live ? (
        <article>
          <h2>{state.subscribed ? "Access suspended" : "Knowledge · ₹0"}</h2>
          {state.role === "owner" && !state.subscribed ? (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                run(async () => {
                  await api("activate", { consent: true });
                  await refresh();
                });
              }}
            >
              <label>
                <input type="checkbox" required /> Enable the free plan for this
                organization. No paid conversion.
              </label>
              <button>Activate free</button>
            </form>
          ) : (
            "Contact your owner or platform operator."
          )}
        </article>
      ) : (
        <>
          <details>
            <summary>Review walkthrough</summary>
            <h2>Try Knowledge with fictional procedures</h2>
            {canUse("docs", 1) && (
              <>
                <h3>Browse procedures</h3>
                <p>Open a document to see its original text. {canUse("docs", 2) &&
                  "You can upload a fictional UTF-8 text or Markdown procedure from the library."}</p>
                {tab !== "documents" && (
                  <button type="button" onClick={() => selectTab("documents")}>Browse library</button>
                )}
              </>
            )}
            {canUse("docs", 1) && canUse("qa", 1) && (
              <>
                <h3>Verify evidence</h3>
                {canUse("qa", 2) ? (
                  <p>Ask for one exact label in a procedure. Knowledge supports labelled clock times and durations, plus specific standalone sentences for times, durations and count limits. Open the citation to check the verbatim quotation and line number. Missing or conflicting evidence leaves the question unanswered.</p>
                ) : (
                  <p>Use an available citation number to inspect its verbatim quotation and source line.</p>
                )}
                {tab !== "qa" && (
                  <button type="button" onClick={() => selectTab("qa")}>Open Q&amp;A</button>
                )}
              </>
            )}
            {canUse("actions", 1) && (
              <>
                <h3>Review actions</h3>
                <p>Search and filter actions, then download the matching rows as CSV. {canUse("actions", 2) &&
                  "Enter the work yourself and select Save action when ready."}</p>
                {tab !== "actions" && (
                  <button type="button" onClick={() => selectTab("actions")}>Open actions</button>
                )}
              </>
            )}
            {!canUse("docs", 1) && !canUse("actions", 1) && (
              <p>Your current grants do not include a Knowledge review area.</p>
            )}
          </details>
          <nav>
            {["documents", "qa", "actions", ...(manager ? ["staff"] : [])].map(
              (k) => (
                <button
                  key={k}
                  aria-pressed={k === tab}
                  onClick={() => selectTab(k)}
                >
                  {k === "qa" ? "Q&A" : k}
                </button>
              ),
            )}
          </nav>
          {tab === "staff" ? (
            <article>
              <h2>Staff permissions</h2>
              <p>Module sets the ceiling for all areas. Role limits apply.</p>
              {staff.map((r) => {
                const locked =
                  r.person === user.name ||
                  r.role === "owner" ||
                  (state.role === "admin" && r.role === "admin");
                const update = (role: string, active: boolean) =>
                  change("membership", { target: r.person, role, active });
                return (
                  <div className="row" key={r.person + r.area}>
                    <b>
                      {r.person} / {r.role}
                    </b>
                    {r.area === "module" &&
                      !locked &&
                      state.role === "owner" && (
                        <>
                          <select
                            value={r.role}
                            onChange={(e) => update(e.target.value, r.active)}
                          >
                            {["member", "admin", "viewer"].map((k) => (
                              <option key={k}>{k}</option>
                            ))}
                          </select>
                          <button onClick={() => update(r.role, !r.active)}>
                            {r.active ? "Disable" : "Restore"}
                          </button>
                        </>
                      )}
                    <label>
                      {r.area}{" "}
                      <select
                        disabled={locked}
                        value={r.level}
                        onChange={(e) =>
                          change("grant", {
                            target: r.person,
                            level: +e.target.value,
                            area: r.area,
                          })
                        }
                      >
                        {["Denied", "View", "Write", "Manage"]
                          .slice(
                            0,
                            r.role === "viewer"
                              ? 2
                              : r.role === "member"
                                ? 3
                                : 4,
                          )
                          .map((k, i) => (
                            <option key={k} value={i}>
                              {k}
                            </option>
                          ))}
                      </select>
                    </label>
                  </div>
                );
              })}
            </article>
          ) : (
            <Knowledge
              key={tab}
              {...{
                tab,
                workspace,
                busy,
                accessRole: state.role,
                api,
                run,
                levels: state.levels,
                question,
                setQuestion: changeQuestion,
                clearRecovery,
                rememberAbstention,
                recoveryCheckpoint,
                restoredAbstention,
                documentTarget,
                openDocuments,
                chooseDocumentQuestion,
                focusQuestion,
                createActionDraft: draftAccess ? createActionDraft : undefined,
                actionDraft: actionDraft?.access === draftAccess ? actionDraft : null,
                verifyActionDraft,
                discardActionDraft,
              }}
            />
          )}
        </>
      )}
    </>
  );
}
