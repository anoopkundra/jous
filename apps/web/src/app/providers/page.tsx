import { redirect } from "next/navigation";
import { AppShell } from "@/components/app-shell";
import { Card } from "@/components/ui/card";
import { ProviderConnections, type ProviderConnection, type TransmissionAuthorization } from "@/components/provider-connections";
import { AccessUnavailable } from "@/components/session-controls";
import { ApiError, readApi, type Me } from "@/lib/api";
import { syntheticPreviewEnabled } from "@/lib/synthetic-preview";

export const dynamic = "force-dynamic";

export default async function ProvidersPage() {
  let me: Me;
  try { me = await readApi<Me>("/api/me"); }
  catch (error) {
    if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    return <AccessUnavailable />;
  }
  let connections: ProviderConnection[];
  try {
    const result = await readApi<{ connections: ProviderConnection[] }>("/api/providers/openai/connections");
    connections = result.connections;
  } catch (error) {
    if (error instanceof ApiError && error.sessionMissing) redirect("/login");
    return <AppShell identityLabel={me.organization.name} activePage="providers"><main className="mx-auto max-w-5xl"><p className="eyebrow">SUPPLY</p><h1 className="page-title">Providers</h1><Card className="mt-7"><h2 className="font-semibold">Provider connections unavailable</h2><p className="mt-2 text-sm leading-6 text-slate-600">Jous could not load connection status. No provider connection state is assumed.</p></Card></main></AppShell>;
  }
  let authorizations: TransmissionAuthorization[] = [];
  let authorizationStateUnavailable = false;
  if (!syntheticPreviewEnabled()) {
    try {
      const lists = await Promise.all(connections.map((connection) =>
        readApi<{ authorizations: TransmissionAuthorization[] }>(`/api/providers/openai/connections/${connection.id}/transmission-authorizations`)));
      authorizations = lists.flatMap((result) => result.authorizations);
    } catch (error) {
      if (error instanceof ApiError && error.sessionMissing) redirect("/login");
      authorizationStateUnavailable = true;
    }
  }
  return <AppShell identityLabel={me.organization.name} activePage="providers">
    <main className="mx-auto max-w-5xl space-y-7">
      <section className="page-heading" aria-labelledby="providers-title"><div>
        <p className="eyebrow">SUPPLY</p><h1 id="providers-title" className="page-title">Providers</h1>
        <p className="page-description">Connect your existing AI provider accounts to Jous. You keep your provider relationship while Jous builds the economic layer around your authorized AI supply.</p>
      </div></section>
      <ProviderConnections initialConnections={connections} initialAuthorizations={authorizations} authorizationStateUnavailable={authorizationStateUnavailable} preview={syntheticPreviewEnabled()} />
    </main>
  </AppShell>;
}
