import Link from "next/link";
import { redirect } from "next/navigation";
import { AppShell } from "@/components/app-shell";
import { Card } from "@/components/ui/card";
import { AccessUnavailable } from "@/components/session-controls";
import { ApiError, readApi, type Me } from "@/lib/api";

export const dynamic = "force-dynamic";

type Overview = {
  project_count: number;
  projects_truncated: boolean;
  task_count: number;
  tasks_truncated: boolean;
  execution_count: number;
  executions_truncated: boolean;
  usage_status: "AVAILABLE" | "PARTIAL" | "UNAVAILABLE";
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  economic_status: "NO_EXECUTION" | "NO_EVIDENCE" | "INCOMPLETE" | "UNAVAILABLE" | "COMPUTED" | "PARTIAL";
  computed_cost_usd: string | null;
  cost_bearer: "JOUS_BORNE" | "CUSTOMER_DIRECT" | null;
  evidence_truncated: boolean;
  models_truncated: boolean;
  providers_truncated: boolean;
  model_mix: { logical_model_id: string; execution_count: number }[];
  provider_mix: { supplier_id: string; underlying_provider: string; reported_provider_id: string | null; execution_count: number }[];
  recent_projects: { project_id: string; project_name: string; created_at: string }[];
};

function count(value: number, truncated: boolean) {
  return `${new Intl.NumberFormat().format(value)}${truncated ? "+" : ""}`;
}

function money(value: string | null) {
  if (value === null || !/^\d+(?:\.\d+)?$/.test(value)) return "—";
  const [whole, fraction = ""] = value.split(".");
  const exactFraction = fraction.replace(/0+$/, "");
  return `$${BigInt(whole).toLocaleString("en-US")}${exactFraction ? `.${exactFraction}` : ""}`;
}

function Metric({ label, value, note, featured = false }: {
  label: string; value: string; note?: string; featured?: boolean;
}) {
  return <Card className={featured ? "border-teal-200 bg-teal-50/50" : ""}>
    <p className="section-kicker">{label}</p>
    <p className={`mt-3 break-all font-mono font-semibold tracking-tight tabular-nums ${featured ? "text-3xl text-slate-950" : "text-2xl text-slate-900"}`}>{value}</p>
    {note && <p className="mt-2 text-xs leading-5 text-slate-500">{note}</p>}
  </Card>;
}

function OverviewContent({ data }: { data: Overview }) {
  const noProjects = data.project_count === 0 && !data.projects_truncated;
  const noTasks = !noProjects && data.task_count === 0 && !data.tasks_truncated;
  const noExecutions = !noProjects && data.execution_count === 0 && !data.executions_truncated;

  return <div className="mx-auto max-w-6xl space-y-8">
    <section className="page-heading" aria-labelledby="overview-title">
      <div>
        <p className="eyebrow">AI ECONOMICS</p>
        <h1 id="overview-title" className="page-title">Overview</h1>
        <p className="page-description">See the AI work, usage, and computed economics Jous can support from current execution evidence.</p>
      </div>
    </section>

    {data.evidence_truncated && <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
      This overview is showing a bounded portion of organization activity. Counts marked “+” are at least the displayed amount, and a complete organization cost is unavailable for this view.
    </div>}
    {!data.evidence_truncated && data.economic_status === "INCOMPLETE" && data.execution_count > 0 && <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
      Economic evidence is incomplete. Jous will show a computed total only when current usage and pricing evidence cover the full set of executions.
    </div>}
    {data.usage_status === "PARTIAL" && !data.evidence_truncated && <div role="status" className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm leading-6 text-amber-950">
      Usage evidence is partial. Token totals include available current evidence and may not represent every execution.
    </div>}

    <section aria-label="Organization economics summary" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">
      <Metric label={data.cost_bearer === "CUSTOMER_DIRECT" ? "Jous reference cost" : "Computed cost"}
        value={data.economic_status === "COMPUTED" ? money(data.computed_cost_usd) : "—"}
        note={data.economic_status === "COMPUTED"
          ? data.cost_bearer === "CUSTOMER_DIRECT"
            ? "Computed from provider-reported usage and qualified provider-published reference rates; not your provider invoice or negotiated cost."
            : "Computed from available usage and applicable Jous pricing; this is not a provider invoice amount."
          : "No complete computed organization total is available."}
        featured />
      <Metric label={data.usage_status === "PARTIAL" || data.evidence_truncated ? "Observed tokens" : "Total tokens"}
        value={data.total_tokens === null ? "—" : new Intl.NumberFormat().format(data.total_tokens)}
        note={data.usage_status === "AVAILABLE" && !data.evidence_truncated ? "Current usage evidence" : "Partial or unavailable evidence"} />
      <Metric label="Projects" value={count(data.project_count, data.projects_truncated)} />
      <Metric label="Tasks" value={count(data.task_count, data.tasks_truncated)} />
      <Metric label="Executions" value={count(data.execution_count, data.executions_truncated)} />
    </section>

    {noProjects && <Card>
      <p className="section-kicker">START WITH A PROJECT</p>
      <h2 className="mt-2 text-lg font-semibold tracking-tight">Organize your AI work</h2>
      <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">Projects give Jous a place to connect workload activity with usage and economic evidence. No project activity is recorded yet.</p>
      <Link href="/projects" className="mt-5 inline-flex min-h-10 items-center rounded-lg bg-teal-800 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700">View Projects</Link>
    </Card>}
    {noTasks && <Card><h2 className="font-semibold">No AI workload activity yet</h2><p className="mt-2 text-sm leading-6 text-slate-600">Your projects are ready. Tasks will appear here after work is added to a project.</p></Card>}
    {noExecutions && <Card><h2 className="font-semibold">No execution economics yet</h2><p className="mt-2 text-sm leading-6 text-slate-600">Tasks are saved, but no executions are recorded. No usage or computed cost is implied.</p></Card>}
    {data.execution_count > 0 && data.usage_status === "UNAVAILABLE" && <Card><h2 className="font-semibold">Usage evidence unavailable</h2><p className="mt-2 text-sm leading-6 text-slate-600">Execution records exist, but current usage evidence is not available for this overview.</p></Card>}

    <div className="grid gap-6 lg:grid-cols-2">
      <Card>
        <div className="flex items-start justify-between gap-4"><div><p className="section-kicker">EXECUTED SUPPLY</p><h2 className="mt-1 text-lg font-semibold">Models and providers used</h2></div></div>
        {data.model_mix.length === 0 && data.provider_mix.length === 0
          ? <p className="mt-4 text-sm leading-6 text-slate-600">Executed model and provider evidence will appear here when it is available.</p>
          : <div className="mt-5 grid gap-5 sm:grid-cols-2">
            <div><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Models</h3><ul className="mt-2 space-y-2">{data.model_mix.map((item) => <li key={item.logical_model_id} className="flex justify-between gap-3 text-sm"><span className="break-all text-slate-700">{item.logical_model_id}</span><span className="shrink-0 font-mono tabular-nums text-slate-500">{item.execution_count}</span></li>)}</ul>{data.models_truncated && <p className="mt-2 text-xs text-slate-500">Additional model groups are not shown.</p>}</div>
            <div><h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">Suppliers / providers</h3><ul className="mt-2 space-y-2">{data.provider_mix.map((item, index) => <li key={`${item.supplier_id}:${item.underlying_provider}:${item.reported_provider_id}:${index}`} className="text-sm text-slate-700"><span>{item.supplier_id} / {item.underlying_provider}</span><span className="ml-2 font-mono tabular-nums text-slate-500">{item.execution_count}</span>{item.reported_provider_id && <span className="mt-0.5 block text-xs text-slate-500">Reported provider: {item.reported_provider_id}</span>}</li>)}</ul>{data.providers_truncated && <p className="mt-2 text-xs text-slate-500">Additional provider groups are not shown.</p>}</div>
          </div>}
      </Card>

      <Card>
        <div className="flex items-start justify-between gap-4"><div><p className="section-kicker">PROJECTS</p><h2 className="mt-1 text-lg font-semibold">Recent projects</h2></div><Link href="/projects" className="text-sm font-semibold text-teal-800 underline decoration-teal-300 underline-offset-4 hover:text-teal-950">All projects</Link></div>
        {data.recent_projects.length === 0
          ? <p className="mt-4 text-sm leading-6 text-slate-600">Projects will appear here when they are created.</p>
          : <ul className="mt-4 divide-y divide-slate-100">{data.recent_projects.map((project) => <li key={project.project_id} className="py-3 first:pt-0 last:pb-0"><Link href={`/projects/${project.project_id}`} className="font-medium text-slate-800 underline decoration-slate-300 underline-offset-4 hover:text-teal-800">{project.project_name}</Link><p className="mt-1 text-xs text-slate-500">Created {new Date(project.created_at).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })}</p></li>)}</ul>}
      </Card>
    </div>
  </div>;
}

export default async function OverviewPage() {
  let me: Me;
  try { me = await readApi<Me>("/api/me"); }
  catch (error) {
    if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    return <AccessUnavailable />;
  }

  let overview: Overview;
  try { overview = await readApi<Overview>("/api/overview"); }
  catch (error) {
    if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    return <AppShell identityLabel={me.organization.name} activePage="overview"><main className="mx-auto max-w-6xl"><p className="eyebrow">AI ECONOMICS</p><h1 className="page-title">Overview</h1><Card className="mt-7"><h2 className="font-semibold">Overview temporarily unavailable</h2><p className="mt-2 text-sm leading-6 text-slate-600">Jous could not load the current organization evidence. No economic total is available.</p></Card></main></AppShell>;
  }
  return <AppShell identityLabel={me.organization.name} activePage="overview"><OverviewContent data={overview} /></AppShell>;
}
