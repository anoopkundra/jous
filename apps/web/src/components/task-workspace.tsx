'use client';
import { useCallback, useEffect, useState } from 'react';
import { Card } from './ui/card';
import { Button } from './ui/button';
import { Textarea } from './ui/textarea';
import { Badge } from './ui/badge';

type Route = { route_id: string; logical_model_id: string; real_execution_eligible: boolean };
type Summary = { id: string; prompt_preview: string; status: string };
type Execution = {
  response_text: string | null;
  status: string;
  usage: Record<string, number> | null;
  usage_status: string;
  error_code: string | null;
};
type Task = { id: string; prompt: string; status: string; execution: Execution | null };

const statusLabels: Record<string, string> = {
  succeeded: 'Completed', refused: 'Declined', known_error: 'Not completed',
  unknown: 'Outcome unknown', claimed: 'Pending',
};

function taskTone(status: string): 'success' | 'warning' | 'danger' | 'neutral' {
  if (status === 'succeeded') return 'success';
  if (status === 'claimed' || status === 'unknown') return 'warning';
  if (status === 'known_error' || status === 'refused') return 'danger';
  return 'neutral';
}

function usageTone(status: string): 'success' | 'warning' | 'neutral' {
  if (status.toUpperCase() === 'AVAILABLE') return 'success';
  if (status.toUpperCase() === 'PARTIAL') return 'warning';
  return 'neutral';
}

function usageLabel(status: string) {
  if (status.toUpperCase() === 'AVAILABLE') return 'Usage available';
  if (status.toUpperCase() === 'PARTIAL') return 'Usage partial';
  return 'Usage unavailable';
}

function humanizeMetric(name: string) {
  return name.replaceAll('_', ' ').replace(/\b\w/g, (character) => character.toUpperCase());
}

export function TaskWorkspace({ projectId }: { projectId: string }) {
  const base = `/api/projects/${projectId}/tasks`;
  const [route, setRoute] = useState<Route | null>(null);
  const [tasks, setTasks] = useState<Summary[]>([]);
  const [selected, setSelected] = useState<Task | null>(null);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [routeOptionsLoaded, setRouteOptionsLoaded] = useState(false);
  const [prompt, setPrompt] = useState('');
  const [context, setContext] = useState('');
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const detail = useCallback(async (id: string) => {
    const response = await fetch(base + '/' + encodeURIComponent(id), { cache: 'no-store', signal: AbortSignal.timeout(45000) });
    if (!response.ok) throw Error();
    setSelected(await response.json());
  }, [base]);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [optionsResult, historyResult] = await Promise.allSettled([
        fetch(base + '/options', { cache: 'no-store', signal: AbortSignal.timeout(45000) }),
        fetch(base, { cache: 'no-store', signal: AbortSignal.timeout(45000) }),
      ]);
      if (optionsResult.status !== 'fulfilled' || !optionsResult.value.ok) throw Error();
      const optionsResponse = optionsResult.value;
      const options = await optionsResponse.json();
      setRoute(options.routes?.[0] ?? null);
      setRouteOptionsLoaded(true);
      if (historyResult.status !== 'fulfilled') throw Error();
      const historyResponse = historyResult.value;
      if (!historyResponse.ok) throw Error();
      const history = await historyResponse.json();
      setTasks(history.tasks ?? []);
      setNextCursor(history.next_cursor ?? null);
      if (history.tasks?.length) await detail(history.tasks[0].id);
      else setSelected(null);
    } catch {
      setError('Tasks are unavailable. Your project is still saved.');
    } finally {
      setLoading(false);
    }
  }, [base, detail]);

  useEffect(() => { void load(); }, [load]);

  async function more() {
    if (!nextCursor) return;
    try {
      const response = await fetch(base + '?after=' + encodeURIComponent(nextCursor), { cache: 'no-store', signal: AbortSignal.timeout(45000) });
      if (!response.ok) throw Error();
      const history = await response.json();
      setTasks((old) => [...old, ...history.tasks.filter((task: Summary) => !old.some((item) => item.id === task.id))]);
      setNextCursor(history.next_cursor ?? null);
    } catch {
      setError('Tasks are unavailable. Your project is still saved.');
    }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (busy || !route?.real_execution_eligible) return;
    setBusy(true);
    setError('');
    try {
      const response = await fetch(base, {
        method: 'POST', signal: AbortSignal.timeout(45000), headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt, task_context: context || null, logical_model_id: route.logical_model_id, route_id: route.route_id, client_request_id: crypto.randomUUID() }),
      });
      if (!response.ok) throw Error();
      const task: Task = await response.json();
      setSelected(task);
      setTasks((old) => [{ id: task.id, prompt_preview: task.prompt.slice(0, 256), status: task.status }, ...old.filter((item) => item.id !== task.id)]);
    } catch {
      setError('Task outcome unavailable. Refresh tasks before submitting another request.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid min-w-0 gap-5 xl:grid-cols-[minmax(250px,.78fr)_minmax(0,1.45fr)]" aria-busy={loading}>
      <div className="space-y-5">
        <Card>
          <div className="flex items-start justify-between gap-3">
            <div><p className="eyebrow">NEW TASK</p><h2 className="mt-1 text-lg font-semibold tracking-tight">New task</h2></div>
            <Badge tone="info">Project-scoped</Badge>
          </div>
          <p className="mt-2 text-sm leading-6 text-slate-600">Keep a task focused. Only this project and the context you enter are included.</p>
          {routeOptionsLoaded && !route?.real_execution_eligible && <div className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-3.5" role="status">
            <div className="flex items-center gap-2"><Badge tone="warning">Unavailable</Badge><span className="text-sm font-semibold text-amber-950">Execution is not enabled</span></div>
            <p className="mt-2 text-xs leading-5 text-amber-900">Supplier admission is still pending. No task will be dispatched.</p>
          </div>}
          <form onSubmit={submit} className="mt-6 grid gap-4">
            <div><label htmlFor="future-task">What should Jous run?</label><Textarea id="future-task" value={prompt} onChange={(event) => setPrompt(event.target.value)} disabled={!route?.real_execution_eligible || busy} placeholder="Task execution will be available when an eligible AI route is active." /></div>
            <div><label htmlFor="task-context">Task context <span className="font-normal text-slate-500">(optional)</span></label><Textarea id="task-context" value={context} onChange={(event) => setContext(event.target.value)} disabled={!route?.real_execution_eligible || busy} placeholder="Add information needed for this task." /></div>
            <Button type="submit" disabled={!route?.real_execution_eligible || busy || !prompt.trim()}>{busy ? 'Submitting…' : 'Run task'}</Button>
          </form>
        </Card>

        <Card className="!p-0">
          <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
            <div><p className="section-kicker">PROJECT ACTIVITY</p><h2 className="mt-1 font-semibold">Tasks</h2></div>
            <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</Button>
          </div>
          {loading && tasks.length === 0 ? <p className="px-5 py-8 text-sm text-slate-500" role="status">Loading saved tasks…</p> : tasks.length === 0 ? <div className="px-5 py-8"><p className="text-sm font-medium text-slate-700">No saved tasks yet</p><p className="mt-1 text-xs leading-5 text-slate-500">Tasks you submit will appear here.</p></div> : <ul className="divide-y divide-slate-100">
            {tasks.map((task) => <li key={task.id}>
              <button type="button" onClick={() => void detail(task.id).catch(() => setError('Task detail unavailable.'))} aria-current={selected?.id === task.id ? 'true' : undefined} className="w-full px-5 py-4 text-left transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-inset focus-visible:outline-teal-700 aria-[current=true]:bg-teal-50/70">
                <span className="flex items-start justify-between gap-3"><span className="line-clamp-2 break-words text-sm font-medium leading-5 text-slate-800">{task.prompt_preview}</span><Badge tone={taskTone(task.status)}>{statusLabels[task.status] ?? 'Recorded'}</Badge></span>
              </button>
            </li>)}
          </ul>}
          {nextCursor && <div className="border-t border-slate-100 p-4"><Button variant="ghost" size="sm" onClick={() => void more()}>Load older tasks</Button></div>}
        </Card>
      </div>

      <section aria-labelledby="task-detail-heading" aria-live="polite" className="min-w-0">
        {error && <p role="alert" className="mb-4 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800">{error}</p>}
        {selected ? <Card className="min-h-72">
          <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 pb-5">
            <div className="min-w-0"><p className="section-kicker">TASK DETAIL</p><h2 id="task-detail-heading" className="mt-2 break-words text-lg font-semibold leading-7 tracking-tight">{selected.prompt}</h2></div>
            <Badge tone={taskTone(selected.status)}>{statusLabels[selected.status] ?? 'Recorded'}</Badge>
          </div>
          <p className="mt-5 text-sm leading-6 text-slate-600">{selected.status === 'claimed' ? 'This task is still pending.' : selected.status === 'unknown' ? 'The outcome could not be confirmed. This task will not be retried.' : selected.status === 'known_error' ? 'The task could not be completed.' : selected.status === 'refused' ? 'The request was declined.' : selected.status === 'succeeded' ? 'The task completed.' : 'Task status is recorded.'}</p>
          {selected.execution?.response_text != null && <div className="mt-6 rounded-xl bg-slate-50 p-4 sm:p-5"><p className="section-kicker mb-3">RESPONSE</p><pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7 text-slate-800">{selected.execution.response_text}</pre></div>}
          {selected.execution && <div className="mt-6 border-t border-slate-100 pt-5">
            <div className="flex flex-wrap items-center justify-between gap-3"><div><p className="section-kicker">EXECUTION EVIDENCE</p><h3 className="mt-1 font-semibold">Usage</h3></div><Badge tone={usageTone(selected.execution.usage_status)}>{usageLabel(selected.execution.usage_status)}</Badge></div>
            {selected.execution.usage && Object.keys(selected.execution.usage).length > 0 ? <dl className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {Object.entries(selected.execution.usage).map(([name, value]) => <div key={name} className="rounded-lg border border-slate-100 bg-white px-3 py-3"><dt className="text-xs text-slate-500">{humanizeMetric(name)}</dt><dd className="mt-1 font-mono text-base font-semibold tabular-nums text-slate-900">{new Intl.NumberFormat().format(value)}</dd></div>)}
            </dl> : <p className="mt-3 text-sm text-slate-600">Usage counts were not available for this execution.</p>}
          </div>}
          {!selected.execution && <div className="mt-6 rounded-xl border border-slate-200 bg-slate-50 p-4"><p className="text-sm font-medium text-slate-700">Execution details are pending</p><p className="mt-1 text-xs leading-5 text-slate-500">Refresh tasks to check for a persisted outcome.</p></div>}
        </Card> : <div className="workspace-panel flex min-h-72 items-center justify-center px-6 py-12 text-center">
          <div><div className="mx-auto grid h-11 w-11 place-items-center rounded-xl bg-slate-100 text-slate-500" aria-hidden="true">↗</div><h2 id="task-detail-heading" className="mt-4 font-semibold">Task details</h2><p className="mt-2 max-w-sm text-sm leading-6 text-slate-600">Select a saved task to review its status, response, and available usage evidence.</p></div>
        </div>}
      </section>
    </div>
  );
}
