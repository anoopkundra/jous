"use client";

import { useState, type FormEvent } from "react";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

export type ProviderConnection = {
  id: string;
  provider_id: "openai";
  authorization_type: "API_KEY";
  status: "ACTIVE" | "INVALID" | "REVOKED";
  validation_status: "NOT_VALIDATED" | "VALIDATION_FAILED";
  display_label: string | null;
  created_at: string;
  updated_at: string;
  last_validated_at: string | null;
  revoked_at: string | null;
};

export function ProviderConnections({ initialConnections, preview = false }: { initialConnections: ProviderConnection[]; preview?: boolean }) {
  const [connections, setConnections] = useState(initialConnections);
  const [mode, setMode] = useState<"connect" | "replace" | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [credential, setCredential] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const active = connections.filter((item) => item.status !== "REVOKED");

  function openForm(nextMode: "connect" | "replace", connectionId?: string) {
    setCredential(""); setLabel(""); setError(null); setSelected(connectionId ?? null); setMode(nextMode);
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(null);
    const path = mode === "replace" && selected
      ? `/api/providers/openai/connections/${selected}/credential`
      : "/api/providers/openai/connections";
    try {
      const response = await fetch(path, {
        method: mode === "replace" ? "PUT" : "POST", cache: "no-store",
        headers: { "content-type": "application/json" },
        body: JSON.stringify(mode === "replace" ? { credential } : { credential, display_label: label || null }),
      });
      if (!response.ok) throw new Error("Connection could not be saved. Check the credential and try again.");
      const result = await response.json() as ProviderConnection;
      setConnections((current) => mode === "replace"
        ? current.map((item) => item.id === result.id ? result : item)
        : [result, ...current]);
      setCredential(""); setLabel(""); setMode(null); setSelected(null);
    } catch {
      setCredential("");
      setError("Connection could not be saved. Try again. Your credential was not retained in this form.");
    } finally { setBusy(false); }
  }

  async function disconnect(connection: ProviderConnection) {
    setBusy(true); setError(null);
    try {
      const response = await fetch(`/api/providers/openai/connections/${connection.id}/revoke`, {
        method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: "{}",
      });
      if (!response.ok) throw new Error();
      const result = await response.json() as ProviderConnection;
      setConnections((current) => current.map((item) => item.id === result.id ? result : item));
    } catch { setError("Jous could not update this connection. Try again."); }
    finally { setBusy(false); }
  }

  if (preview) return <Card><p className="section-kicker">SYNTHETIC PROVIDER STATE</p><h2 className="mt-2 text-xl font-semibold">OpenAI</h2><p className="mt-2 text-sm text-slate-600">Development preview: provider connections and credential entry are unavailable. No provider is contacted.</p></Card>;
  return <div className="space-y-5">
    <Card>
      <div className="flex flex-wrap items-start justify-between gap-5">
        <div>
          <p className="section-kicker">OPENAI API</p>
          <h2 className="mt-2 text-xl font-semibold tracking-tight text-slate-900">OpenAI</h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-600">Connect an OpenAI API credential. Your provider relationship remains yours; this connection does not make a route available or enable execution.</p>
        </div>
        <button type="button" onClick={() => openForm("connect")} className="min-h-10 rounded-lg bg-teal-800 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700">{active.length ? "Add another OpenAI account" : "Connect OpenAI"}</button>
      </div>
      {active.length > 0 && <div className="mt-6 space-y-3">{active.map((item) => <div key={item.id} className="rounded-xl border border-teal-100 bg-teal-50/50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div><p className="font-semibold text-slate-900">{item.status === "ACTIVE" ? "Connected" : "Connection needs attention"}</p>
            <p className="mt-1 text-sm text-slate-600">Credential lifecycle is {item.status === "ACTIVE" ? "active" : "inactive"}. OpenAI has not been contacted to validate it.</p>
            {item.display_label && <p className="mt-2 text-xs text-slate-500">{item.display_label}</p>}
          </div>
          <div className="flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => openForm("replace", item.id)} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 hover:border-teal-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700 disabled:opacity-50">Replace credential</button>
            <button type="button" disabled={busy} onClick={() => void disconnect(item)} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 hover:border-red-300 hover:text-red-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700 disabled:opacity-50">Disconnect</button>
          </div>
        </div>
      </div>)}</div>}
      {active.length === 0 && connections.some((item) => item.status === "REVOKED") && <p className="mt-5 text-sm text-slate-600">This OpenAI connection is disconnected. You can connect another API credential when ready.</p>}
      {active.length === 0 && connections.length === 0 && <p className="mt-5 text-sm text-slate-600">No OpenAI API connection yet.</p>}
    </Card>

    {mode && <Card>
      <h2 className="text-lg font-semibold">{mode === "replace" ? "Replace OpenAI credential" : "Connect OpenAI"}</h2>
      <p className="mt-2 text-sm leading-6 text-slate-600">Enter an OpenAI API credential. It is sent once to Jous for secure storage and is never shown again.</p>
      <form className="mt-5 max-w-xl space-y-4" onSubmit={(event) => void submit(event)}>
        {mode === "connect" && <div><label htmlFor="openai-display-label">Optional label</label><Input id="openai-display-label" value={label} onChange={(event) => setLabel(event.target.value)} maxLength={120} autoComplete="off" /></div>}
        <div><label htmlFor="openai-credential">OpenAI API credential</label><Input id="openai-credential" type="password" autoComplete="new-password" value={credential} onChange={(event) => setCredential(event.target.value)} required maxLength={8192} spellCheck={false} /></div>
        {error && <p role="alert" className="text-sm text-red-800">{error}</p>}
        <div className="flex flex-wrap gap-3">
          <button type="submit" disabled={busy || credential.length === 0} className="min-h-10 rounded-lg bg-teal-800 px-4 py-2 text-sm font-semibold text-white hover:bg-teal-900 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700 disabled:opacity-50">{busy ? "Saving…" : mode === "replace" ? "Replace credential" : "Save connection"}</button>
          <button type="button" disabled={busy} onClick={() => { setCredential(""); setMode(null); setSelected(null); setError(null); }} className="min-h-10 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700">Cancel</button>
        </div>
      </form>
    </Card>}
    {error && !mode && <p role="alert" className="text-sm text-red-800">{error}</p>}
  </div>;
}
