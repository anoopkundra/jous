import Link from "next/link";
import type { ReactNode } from "react";
import { SessionControls } from "@/components/session-controls";

export function AppShell({
  identityLabel,
  activePage,
  children,
}: {
  identityLabel: string;
  activePage: "overview" | "projects";
  children: ReactNode;
}) {
  const overviewActive = activePage === "overview";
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
          <SessionControls />
        </div>
      </header>

      <nav className="mobile-primary-nav" aria-label="Primary navigation">
        <Link href="/overview" aria-current={overviewActive ? "page" : undefined}
          className={`primary-nav-link${overviewActive ? " active" : ""}`}>
          Overview
        </Link>
        <Link href="/projects" aria-current={!overviewActive ? "page" : undefined}
          className={`primary-nav-link${!overviewActive ? " active" : ""}`}>
          Projects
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
            <Link href="/projects" aria-current={!overviewActive ? "page" : undefined}
              className={`primary-nav-link${!overviewActive ? " active" : ""}`}>
              <span className="nav-mark" aria-hidden="true">P</span>
              Projects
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
