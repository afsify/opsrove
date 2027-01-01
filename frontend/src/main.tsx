import { useState, useEffect, useCallback } from "react";
import { createRoot } from "react-dom/client";
import { Workspace } from "./features/platform/Workspace";
import "./style.css";
type Session = {
  name: string;
  orgs: string[];
  operator: boolean;
  csrf: string;
  expires: string;
};
function App() {
  const [limits, D] = useState<any>(),
    [user, U] = useState<Session>(),
    [org, O] = useState(""),
    [error, E] = useState(""),
    [busy, B] = useState(false);
  async function run(task: () => Promise<unknown>) {
    B(true);
    E("");
    try {
      await task();
    } catch (e) {
      E(String(e));
    } finally {
      B(false);
    }
  }
  const api = useCallback(
    async (op: string, data: any = {}, file?: File, signal?: AbortSignal) => {
      const res = await fetch(
        "/api/" +
          (["login", "logout", "logout-all"].includes(op) ? "" : org + "/") +
          op +
          (file ? "?name=" + encodeURIComponent(file.name) : ""),
        {
          method: "POST",
          signal,
          headers: {
            "X-CSRF-Token": user?.csrf || "",
            "Content-Type": file
              ? "application/octet-stream"
              : "application/json",
          },
          body: file || JSON.stringify(data),
        },
      );
      const r = await res.json();
      signal?.throwIfAborted();
      if (res.status === 401 && op !== "login") {
        U(undefined);
        O("");
        throw Error("Session ended. Sign in again.");
      }
      if (!res.ok)
        throw Object.assign(
          new Error(
            typeof r.detail === "string"
              ? r.detail
              : "Check the input and try again.",
          ),
          { status: res.status },
        );
      return r;
    },
    [org, user?.csrf],
  );
  useEffect(() => {
    run(async () => {
      D(await (await fetch("/api/limits")).json());
      await bootstrap();
    });
  }, []);
  async function bootstrap() {
    const r = await fetch("/api/session", { cache: "no-store" });
    if (r.status === 401) {
      U(undefined);
      O("");
      return;
    }
    if (!r.ok) throw Error("Could not verify session.");
    const session: Session = await r.json();
    O(session.operator ? "_" : session.orgs[0] || "");
    U(session);
  }
  useEffect(() => {
    if (!user) return;
    const timer = setTimeout(
      () => {
        U(undefined);
        O("");
        E("Session expired. Sign in again.");
      },
      Math.max(0, Date.parse(user.expires) - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [user]);
  function logout(all = false) {
    run(async () => {
      await api(all ? "logout-all" : "logout");
      U(undefined);
      O("");
    });
  }
  return (
    <main>
      <header>
        <strong>◈ OpsRove</strong>
        <small>LOCAL / SYNTHETIC</small>
        {user && (
          <>
            <b>{user.name}</b>
            {!user.operator && (
              <select
                aria-label="Workspace"
                disabled={busy}
                value={org}
                onChange={(e) => {
                  E("");
                  O(e.target.value);
                }}
              >
                {user.orgs.map((s: string) => (
                  <option key={s}>{s}</option>
                ))}
              </select>
            )}
            <button disabled={busy} onClick={() => logout()}>
              Log out
            </button>
            <button disabled={busy} onClick={() => logout(true)}>
              Log out everywhere
            </button>
          </>
        )}
      </header>
      {error && <aside role="alert">{error}</aside>}
      {busy && <progress />}
      <fieldset disabled={busy}>
        {!user ? (
          <>
            <section className="hero">
              <div>
                <small>01 / KNOWLEDGE</small>
                <h1>
                  Find the rule.
                  <br />
                  <em>See the proof.</em>
                </h1>
                <p>
                  Keep your team’s operating policies together. Trace answers to
                  exact lines and turn decisions into assigned work.
                </p>
                <a href="#signin">Explore a workspace ↓</a>
              </div>
              <article className="sample">
                <small>CEDAR • SAMPLE QUERY</small>
                <h2>What is the dispatch deadline?</h2>
                <blockquote>
                  Dispatch deadline: 16:00 IST. <b>[1]</b>
                </blockquote>
                <small>CEDAR.MD / DISPATCH / LINE 2</small>
              </article>
            </section>
            <div className="grid">
              {[
                "Documents|Upload private Markdown and plain text. Each organization has its own library.",
                "Evidence Q&A|Look up explicit clock times, durations, and count limits with source citations.",
                "Manual actions|Assign work, attach a citation and follow progress through completion.",
              ].map((x, i) => (
                <article key={x}>
                  <small>0{i + 1} / KNOWLEDGE</small>
                  <h2>{x.split("|")[0]}</h2>
                  {x.split("|")[1]}
                </article>
              ))}
            </div>
            {limits && (
              <section id="signin">
                <div>
                  <h2>₹0 / organization</h2>
                  <p>
                    {limits.count} files · {limits.file} bytes each ·{" "}
                    {limits.total} bytes total
                  </p>
                  Owner opt-in. No card, renewal or paid conversion.
                </div>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const data = Object.fromEntries(
                      new FormData(e.currentTarget),
                    );
                    run(async () => {
                      await api("login", data);
                      await bootstrap();
                    });
                  }}
                >
                  <small>PRIVATE WORKSPACE</small>
                  <b>Sign in to OpsRove</b>
                  <label>
                    Local username
                    <input
                      name="username"
                      required
                      autoComplete="username"
                      maxLength={256}
                    />
                  </label>
                  <label>
                    Password
                    <input
                      name="password"
                      type="password"
                      required
                      autoComplete="current-password"
                      maxLength={256}
                    />
                  </label>
                  <button>Sign in</button>
                  <span>Use credentials provisioned on this computer.</span>
                </form>
              </section>
            )}
          </>
        ) : org ? (
          <Workspace
            key={JSON.stringify([org, user.name, user.csrf])}
            api={api}
            run={run}
            user={user}
            workspace={org}
            busy={busy}
          />
        ) : (
          <p>No active memberships</p>
        )}
      </fieldset>
    </main>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
