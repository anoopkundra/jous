import Link from "next/link";
import type { ReactNode } from "react";
import { SessionControls } from "@/components/session-controls";
import { syntheticPreviewEnabled } from "@/lib/synthetic-preview";

export function AppShell({
  identityLabel,
  activePage,
  children,
}: {
  identityLabel: string;
  activePage: "overview" | "projects" | "providers";
  children: ReactNode;
}) {
  const overviewActive = activePage === "overview";
  const projectsActive = activePage === "projects";
  const providersActive = activePage === "providers";
  return (
    <div className="app-shell">
      <header className="app-header">
        <Link href="/overview" className="brand" aria-label="Jous overview">
          jous<span>.</span>
        </Link>
        <div className="app-account">
          <span className="organization-label" title={identityLabel} aria-label={`Current organization or project: ${identityLabel}`}>
            {identityLabel}
          </span>
          {syntheticPreviewEnabled() ? <span className="text-xs font-semibold text-amber-800">Development • Synthetic Data</span> : <SessionControls />}
        </div>
      </header>

      <nav className="mobile-primary-nav" aria-label="Primary navigation">
        <Link href="/overview" aria-current={overviewActive ? "page" : undefined}
          className={`primary-nav-link${overviewActive ? " active" : ""}`}>
          Overview
        </Link>
        <Link href="/projects" aria-current={projectsActive ? "page" : undefined}
          className={`primary-nav-link${projectsActive ? " active" : ""}`}>
          Projects
        </Link>
        <Link href="/providers" aria-current={providersActive ? "page" : undefined}
          className={`primary-nav-link${providersActive ? " active" : ""}`}>
          Providers
        </Link>
      </nav>

      <div className="app-body">
        <aside className="desktop-sidebar" aria-label="Application navigation">
          <p className="sidebar-label">JOUS</p>
          <nav aria-label="Primary navigation">
            <Link href="/overview" aria-current={overviewActive ? "page" : undefined}
              className={`primary-nav-link${overviewActive ? " active" : ""}`}>
              <span className="nav-mark" aria-hidden="true">O</span>
              Overview
            </Link>
            <Link href="/projects" aria-current={projectsActive ? "page" : undefined}
              className={`primary-nav-link${projectsActive ? " active" : ""}`}>
              <span className="nav-mark" aria-hidden="true">P</span>
              Projects
            </Link>
            <Link href="/providers" aria-current={providersActive ? "page" : undefined}
              className={`primary-nav-link${providersActive ? " active" : ""}`}>
              <span className="nav-mark" aria-hidden="true">↗</span>
              Providers
            </Link>
          </nav>
          <div className="sidebar-note">
            <span className="eyebrow">JOUS</span>
            <p>Make every AI dollar go further.</p>
          </div>
        </aside>
        <div className="app-content">{children}</div>
      </div>
    </div>
  );
}
