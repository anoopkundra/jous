import Link from "next/link";
import { redirect } from "next/navigation";
import { readApi, ApiError, type Me, type ProjectPage } from "@/lib/api";
import { ProjectCreateForm } from "@/components/project-create-form";
import { AccessUnavailable } from "@/components/session-controls";
import { AppShell } from "@/components/app-shell";
import { Card } from "@/components/ui/card";
import { syntheticPreviewEnabled } from "@/lib/synthetic-preview";
export const dynamic = "force-dynamic";
export default async function Projects({ searchParams }: { searchParams: Promise<{ after?: string }> }) {
  let me: Me; let page: ProjectPage;
  try { me = await readApi<Me>("/api/me"); const { after } = await searchParams;
    page = await readApi<ProjectPage>("/api/projects" + (after ? "?after=" + encodeURIComponent(after) : ""));
  } catch (error) { if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    return <AccessUnavailable />; }
  return <AppShell identityLabel={me.organization.name} activePage="projects">
    <div className="mx-auto max-w-6xl space-y-8">
      <section className="page-heading" aria-labelledby="projects-title">
        <div>
          <p className="eyebrow">AI ECONOMICS</p>
          <h1 id="projects-title" className="page-title">Projects</h1>
          <p className="page-description">Organize AI workloads into projects to understand usage, cost, routing, and economics.</p>
        </div>
        <p className="section-kicker">{page.projects.length} {page.projects.length === 1 ? "project" : "projects"} on this page</p>
      </section>

      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_340px]">
        <section aria-labelledby="project-list-title" className="min-w-0">
          <div className="mb-4 flex items-center justify-between gap-4">
            <h2 id="project-list-title" className="text-sm font-semibold text-slate-700">Your projects</h2>
            {page.next_cursor && <Link className="text-sm font-semibold text-teal-800 underline decoration-teal-300 underline-offset-4 hover:text-teal-950" href={`/projects?after=${page.next_cursor}`}>More projects</Link>}
          </div>
          {page.projects.length > 0 ? <div className="grid gap-4 sm:grid-cols-2">
            {page.projects.map((project) => <Link href={`/projects/${project.id}`} key={project.id} className="group rounded-2xl focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-teal-700">
              <Card className="h-full min-h-48 transition-all group-hover:-translate-y-0.5 group-hover:border-teal-300 group-hover:shadow-md">
                <div className="flex items-start justify-between gap-4">
                  <div className="grid h-10 w-10 shrink-0 place-items-center rounded-xl border border-teal-100 bg-teal-50 text-sm font-bold text-teal-800" aria-hidden="true">{project.name.charAt(0).toUpperCase()}</div>
                  <span className="text-xs font-semibold text-teal-800">Open workspace <span aria-hidden="true">↗</span></span>
                </div>
                <h3 className="mt-6 break-words text-lg font-semibold tracking-tight text-slate-900">{project.name}</h3>
                <p className="mt-2 line-clamp-3 break-words text-sm leading-6 text-slate-600">{project.description || "A focused space for project work."}</p>
                <p className="mt-5 border-t border-slate-100 pt-3 text-xs text-slate-500">Created {new Date(project.created_at).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" })}</p>
              </Card>
            </Link>)}
          </div> : <div className="workspace-panel px-6 py-12 text-center sm:px-10">
            <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-teal-50 text-xl font-semibold text-teal-800" aria-hidden="true">+</div>
            <h2 className="mt-5 text-lg font-semibold tracking-tight">Start with your first project</h2>
            <p className="mx-auto mt-2 max-w-md text-sm leading-6 text-slate-600">Group related AI work so Jous can measure its usage and economics as it grows.</p>
            <p className="mt-5 text-xs font-medium text-slate-500">Create your first project using the form.</p>
          </div>}
        </section>

        <Card className="xl:sticky xl:top-24">
          <p className="eyebrow">NEW PROJECT</p>
          <h2 className="mt-2 text-xl font-semibold tracking-tight">Create a project</h2>
          <p className="mb-6 mt-2 text-sm leading-6 text-slate-600">Group related AI tasks under one economic view.</p>
          {syntheticPreviewEnabled() ? <p className="text-sm text-slate-600">Project creation is unavailable in this read-only synthetic preview.</p> : <ProjectCreateForm />}
        </Card>
      </div>
    </div>
  </AppShell>;
}
