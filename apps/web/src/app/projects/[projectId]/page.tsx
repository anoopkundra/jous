import { TaskWorkspace } from "@/components/task-workspace";
import { ProjectEconomics } from "@/components/project-economics";
import Link from "next/link";
import { redirect } from "next/navigation";
import { readApi, ApiError, type Project } from "@/lib/api";
import { AccessUnavailable } from "@/components/session-controls";
import { AppShell } from "@/components/app-shell";
import { Card } from "@/components/ui/card";
export const dynamic = "force-dynamic";
export default async function Workspace({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = await params; let project: Project;
  try { project = await readApi<Project>(`/api/projects/${projectId}`); }
  catch (error) { if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    if (error instanceof ApiError && [401, 403].includes(error.status)) return <AccessUnavailable />;
    return <main className="mx-auto max-w-3xl px-6 py-12"><Link href="/projects" className="text-sm font-semibold text-teal-800 underline underline-offset-4">Projects</Link><Card className="mt-8"><p className="eyebrow">PROJECT</p><h1 className="mt-2 text-2xl font-semibold">Project unavailable</h1><p className="mt-3 leading-6 text-slate-600">This project is unavailable to your account. Return to Projects to continue.</p></Card></main>; }
  return <AppShell identityLabel={project.name} activePage="projects">
    <div className="mx-auto max-w-6xl space-y-7">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Link href="/projects" aria-label="Project list" className="font-semibold text-slate-500 underline decoration-slate-300 underline-offset-4 hover:text-teal-800">Projects</Link>
        <span className="text-slate-400" aria-hidden="true">/</span>
        <span className="min-w-0 truncate font-medium text-slate-700" aria-current="page">{project.name}</span>
      </div>
      <section className="page-heading" aria-labelledby="project-title">
        <div className="min-w-0">
          <p className="eyebrow">PROJECT</p>
          <h1 id="project-title" className="page-title break-words">{project.name}</h1>
          {project.description && <p className="page-description whitespace-pre-wrap">{project.description}</p>}
        </div>
        <span className="section-kicker rounded-full border border-slate-200 bg-white px-3 py-1.5">Project</span>
      </section>
      <ProjectEconomics projectId={project.id} />
      <TaskWorkspace projectId={project.id} />
    </div>
  </AppShell>;
}
