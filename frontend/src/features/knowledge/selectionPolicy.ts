type Pending = { current: AbortController | null };
type Selection = {
  load: (signal: AbortSignal) => Promise<string[]>;
  loading: () => void;
  ready: (questions: string[]) => void;
  choose: (question: string) => void;
  error: (error: { status?: number }) => void;
};

export function refreshUnlessSelecting(pending: Pending, refresh: () => void) {
  if (!pending.current) refresh();
}

export async function revalidateSelection(
  pending: Pending,
  question: string,
  selection: Selection,
) {
  if (pending.current) return;
  const request = new AbortController();
  pending.current = request;
  try {
    selection.loading();
    const current = await selection.load(request.signal);
    if (request.signal.aborted || pending.current !== request) return;
    selection.ready(current);
    if (current.includes(question)) selection.choose(question);
  } catch (error) {
    if (!request.signal.aborted && pending.current === request)
      selection.error(error as { status?: number });
  } finally {
    if (pending.current === request) pending.current = null;
  }
}
