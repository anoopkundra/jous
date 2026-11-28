'use client';

import { useEffect, useState } from 'react';
import { Card } from './ui/card';
import { Badge } from './ui/badge';

type Supply = {
  logical_model_id: string;
  supplier_id: string;
  underlying_provider: string;
  reported_provider_id: string | null;
  route_id: string | null;
  execution_count: number;
};
type Economics = {
  project_id: string;
  task_count: number;
  execution_count: number;
  usage_status: 'AVAILABLE' | 'PARTIAL' | 'UNAVAILABLE';
  usage_event_count: number;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  economic_status: 'NO_EXECUTION' | 'NO_EVIDENCE' | 'INCOMPLETE' | 'UNAVAILABLE' | 'COMPUTED' | 'PARTIAL';
  computed_cost_usd: string | null;
  cost_bearer: 'JOUS_BORNE' | 'CUSTOMER_DIRECT' | null;
  receipt_count: number;
  executed_supply: Supply[];
};

function count(value: number | null) {
  return value == null ? '—' : new Intl.NumberFormat().format(value);
}

function money(value: string | number) {
  const raw = String(value);
  if (!/^\d+(\.\d+)?$/.test(raw)) return 'Unavailable';
  const [whole, fraction = ''] = raw.split('.');
  const exactFraction = fraction.replace(/0+$/, '');
  const grouped = BigInt(whole).toLocaleString('en-US');
  return `$${grouped}${exactFraction ? `.${exactFraction}` : ''}`;
}

function economicsLabel(state: Economics['economic_status'], bearer: Economics['cost_bearer']) {
  if (state === 'COMPUTED' && bearer === 'CUSTOMER_DIRECT') return 'Jous reference cost';
  if (state === 'COMPUTED') return 'Computed cost';
  if (state === 'NO_EXECUTION') return 'No execution yet';
  if (state === 'NO_EVIDENCE') return 'No economic evidence';
  if (state === 'INCOMPLETE' || state === 'PARTIAL') return 'Economic evidence incomplete';
  if (state === 'UNAVAILABLE') return 'Economic evidence unavailable';
  return 'No computed cost available';
}

function usageLabel(state: Economics['usage_status']) {
  return state === 'AVAILABLE' ? 'Usage complete' : state === 'PARTIAL' ? 'Usage partial' : 'Usage unavailable';
}

export function ProjectEconomics({ projectId }: { projectId: string }) {
  const [data, setData] = useState<Economics | null>(null);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void fetch(`/api/projects/${encodeURIComponent(projectId)}/economics`, {
      cache: 'no-store', signal: controller.signal,
    }).then(async (response) => {
      if (!response.ok) throw new Error();
      return response.json() as Promise<Economics>;
    }).then(setData).catch(() => {
      if (!controller.signal.aborted) setFailed(true);
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [projectId]);

  return <section aria-labelledby="project-economics-title" aria-busy={loading}>
    <Card className="!p-0">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 px-5 py-4">
        <div><p className="section-kicker">PROJECT ECONOMICS</p><h2 id="project-economics-title" className="mt-1 font-semibold">Economic evidence</h2></div>
        {data && <Badge tone={data.usage_status === 'AVAILABLE' ? 'success' : data.usage_status === 'PARTIAL' ? 'warning' : 'neutral'}>{usageLabel(data.usage_status)}</Badge>}
      </div>
      <div className="grid gap-5 px-5 py-5 md:grid-cols-[minmax(0,1.2fr)_minmax(220px,.8fr)] md:px-6">
        <div className="min-w-0">
          {loading ? <p className="text-sm text-slate-500" role="status">Loading project economics…</p>
            : failed || !data ? <p className="text-sm leading-6 text-slate-600" role="status">Project economic evidence is currently unavailable.</p>
              : <>
                <p className="text-sm font-medium text-slate-600">{economicsLabel(data.economic_status, data.cost_bearer)}</p>
                {data.economic_status === 'COMPUTED' && data.computed_cost_usd !== null
                  ? <p className="mt-1 break-all font-mono text-3xl font-semibold tracking-tight tabular-nums text-slate-950">{money(data.computed_cost_usd)}</p>
                  : <p className="mt-1 text-2xl font-semibold tracking-tight text-slate-400">—</p>}
                {data.economic_status === 'COMPUTED' && data.computed_cost_usd !== null
                  ? <p className="mt-2 max-w-2xl text-xs leading-5 text-slate-500">{data.cost_bearer === 'CUSTOMER_DIRECT'
                    ? 'Computed from provider-reported usage and qualified provider-published reference rates. This is not your provider invoice or negotiated cost.'
                    : 'Computed from available usage and the applicable Jous pricing version; this is not a provider invoice amount.'}</p>
                  : <p className="mt-2 max-w-2xl text-xs leading-5 text-slate-500">A dollar amount appears only when current usage and pricing evidence support a complete computed project total.</p>}
              </>}
        </div>
        {data && !failed && <dl className="grid grid-cols-2 gap-3 md:grid-cols-2">
          <div className="rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-3"><dt className="text-xs text-slate-500">Tasks</dt><dd className="mt-1 font-mono text-lg font-semibold tabular-nums text-slate-900">{count(data.task_count)}</dd></div>
          <div className="rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-3"><dt className="text-xs text-slate-500">Executions</dt><dd className="mt-1 font-mono text-lg font-semibold tabular-nums text-slate-900">{count(data.execution_count)}</dd></div>
          <div className="rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-3"><dt className="text-xs text-slate-500">Input tokens</dt><dd className="mt-1 font-mono text-lg font-semibold tabular-nums text-slate-900">{count(data.input_tokens)}</dd></div>
          <div className="rounded-lg border border-slate-100 bg-slate-50/70 px-3 py-3"><dt className="text-xs text-slate-500">Output tokens</dt><dd className="mt-1 font-mono text-lg font-semibold tabular-nums text-slate-900">{count(data.output_tokens)}</dd></div>
        </dl>}
      </div>
      {data && !failed && data.executed_supply.length > 0 && <div className="border-t border-slate-100 px-5 py-4 md:px-6">
        <p className="section-kicker">EXECUTED SUPPLY</p>
        <ul className="mt-3 flex flex-wrap gap-2">
          {data.executed_supply.map((item, index) => <li key={`${item.logical_model_id}:${item.supplier_id}:${item.underlying_provider}:${item.route_id}:${index}`} className="max-w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs leading-5 text-slate-700">
            <span className="font-semibold">{item.logical_model_id}</span><span className="text-slate-400"> · </span>{item.supplier_id}<span className="text-slate-400"> / </span>{item.underlying_provider}
            {item.reported_provider_id && <span className="block text-slate-500">Reported provider: {item.reported_provider_id}</span>}
          </li>)}
        </ul>
      </div>}
    </Card>
  </section>;
}
