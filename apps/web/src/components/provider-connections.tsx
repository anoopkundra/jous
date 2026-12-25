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

export type TransmissionPurpose = "OPENAI_INPUT_COUNT" | "OPENAI_RESPONSES_EXECUTION";
export type TransmissionAuthorization = {
  id: string;
  connection_id: string;
  provider_id: "openai";
  authorization_version: number;
  purposes: TransmissionPurpose[];
  policy_version: string;
  created_at: string;
  revoked_at: string | null;
};

export function ProviderConnections({ initialConnections, initialAuthorizations = [], authorizationStateUnavailable = false, preview = false }: { initialConnections: ProviderConnection[]; initialAuthorizations?: TransmissionAuthorization[]; authorizationStateUnavailable?: boolean; preview?: boolean }) {
  const [connections, setConnections] = useState(initialConnections);
  const [authorizations, setAuthorizations] = useState(initialAuthorizations);
  const [mode, setMode] = useState<"connect" | "replace" | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [credential, setCredential] = useState("");
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [consent, setConsent] = useState<Record<string, TransmissionPurpose[]>>({});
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

  async function grant(connection: ProviderConnection) {
    const purposes = consent[connection.id] ?? [];
    if (purposes.length === 0) { setError("Choose at least one purpose and confirm customer consent."); return; }
    setBusy(true); setError(null);
    try {
      const response = await fetch(`/api/providers/openai/connections/${connection.id}/transmission-authorizations`, {
        method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: JSON.stringify({ purposes }),
      });
      if (!response.ok) throw new Error();
      const result = await response.json() as TransmissionAuthorization;
      setAuthorizations((current) => [result, ...current.map((item) => item.connection_id === connection.id && item.revoked_at === null ? { ...item, revoked_at: result.created_at } : item)]);
      setConsent((current) => ({ ...current, [connection.id]: [] }));
    } catch { setError("Jous could not save this transmission authorization. No authorization was assumed."); }
    finally { setBusy(false); }
  }

  async function revoke(authorization: TransmissionAuthorization) {
    setBusy(true); setError(null);
    try {
      const response = await fetch(`/api/providers/openai/connections/transmission-authorizations/${authorization.id}/revoke`, {
        method: "POST", cache: "no-store", headers: { "content-type": "application/json" }, body: "{}",
      });
      if (!response.ok) throw new Error();
      const result = await response.json() as TransmissionAuthorization;
      setAuthorizations((current) => current.map((item) => item.id === result.id ? result : item));
    } catch { setError("Jous could not revoke this transmission authorization. Its state was not assumed to change."); }
    finally { setBusy(false); }
  }

  function togglePurpose(connectionId: string, purpose: TransmissionPurpose, checked: boolean) {
    setConsent((current) => {
      const purposes = new Set(current[connectionId] ?? []);
      if (checked) purposes.add(purpose); else purposes.delete(purpose);
      return { ...current, [connectionId]: [...purposes] };
    });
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
        <section className="mt-5 border-t border-teal-100 pt-4" aria-label={`Transmission authorization for ${item.display_label ?? "OpenAI connection"}`}>
          <h3 className="font-semibold text-slate-900">Customer transmission authorization</h3>
          <p className="mt-1 text-sm leading-6 text-slate-600">Connecting a provider never grants consent. Choose each purpose and explicitly authorize Jous to transmit the corresponding data to this OpenAI connection. Granting a new authorization replaces this connection’s current active purposes with the selected purposes.</p>
          {authorizationStateUnavailable && <p role="alert" className="mt-3 text-sm text-red-800">Authorization state is unavailable. No authorization is assumed; granting and revocation controls are disabled until it can be verified.</p>}
          <div className="mt-3 space-y-2 text-sm">
            {!authorizationStateUnavailable && (authorizations.filter((authorization) => authorization.connection_id === item.id)).map((authorization) => <div key={authorization.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 bg-white p-3">
              <div><p className="font-medium">{authorization.revoked_at ? "Revoked" : "Active"} authorization · v{authorization.authorization_version}</p><p className="mt-1 text-slate-600">{authorization.purposes.map((purpose) => purpose === "OPENAI_INPUT_COUNT" ? "Input count" : "Responses execution").join(" and ")}</p></div>
              {!authorization.revoked_at && <button type="button" disabled={busy || authorizationStateUnavailable} onClick={() => void revoke(authorization)} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 hover:border-red-300 hover:text-red-800 disabled:opacity-50">Revoke authorization</button>}
            </div>)}
            {!authorizationStateUnavailable && (authorizations.filter((authorization) => authorization.connection_id === item.id).length === 0) && <p className="text-slate-600">No transmission authorization. No customer data may be sent under this connection.</p>}
          </div>
          {item.status !== "ACTIVE" && <p className="mt-3 text-sm text-slate-600">This connection is inactive. Reactivate the connection before granting new transmission authorization.</p>}
          <fieldset className="mt-4 space-y-2" disabled={busy || authorizationStateUnavailable || item.status !== "ACTIVE"}>
            <legend className="text-sm font-semibold text-slate-800">Grant explicit consent for</legend>
            <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" checked={(consent[item.id] ?? []).includes("OPENAI_INPUT_COUNT")} onChange={(event) => togglePurpose(item.id, "OPENAI_INPUT_COUNT", event.target.checked)} />OpenAI input count</label>
            <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" checked={(consent[item.id] ?? []).includes("OPENAI_RESPONSES_EXECUTION")} onChange={(event) => togglePurpose(item.id, "OPENAI_RESPONSES_EXECUTION", event.target.checked)} />OpenAI Responses execution</label>
          </fieldset>
          <button type="button" disabled={busy || authorizationStateUnavailable || item.status !== "ACTIVE" || (consent[item.id] ?? []).length === 0} onClick={() => void grant(item)} className="mt-3 min-h-9 rounded-lg bg-teal-800 px-3 text-sm font-semibold text-white hover:bg-teal-900 disabled:opacity-50">Grant selected authorization</button>
        </section>
      </div>)}</div>}
      {connections.filter((item) => item.status === "REVOKED").map((item) => {
        const history = authorizations.filter((authorization) => authorization.connection_id === item.id);
        return <section key={item.id} className="mt-5 rounded-xl border border-slate-200 bg-white p-4" aria-label="Disconnected connection authorization history">
          <h3 className="font-semibold text-slate-900">Disconnected connection{item.display_label ? ` · ${item.display_label}` : ""}</h3>
          {authorizationStateUnavailable ? <p className="mt-2 text-sm text-red-800">Authorization state is unavailable. No state is assumed.</p> : history.length === 0 ? <p className="mt-2 text-sm text-slate-600">No transmission authorizations recorded.</p> : <div className="mt-3 space-y-2">{history.map((authorization) => <div key={authorization.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-slate-200 p-3 text-sm"><div><p className="font-medium">{authorization.revoked_at ? "Revoked" : "Active"} authorization · v{authorization.authorization_version}</p><p className="mt-1 text-slate-600">{authorization.purposes.map((purpose) => purpose === "OPENAI_INPUT_COUNT" ? "Input count" : "Responses execution").join(" and ")}</p></div>{!authorization.revoked_at && <button type="button" disabled={busy || authorizationStateUnavailable} onClick={() => void revoke(authorization)} className="min-h-9 rounded-lg border border-slate-300 bg-white px-3 text-sm font-semibold text-slate-700 hover:border-red-300 hover:text-red-800 disabled:opacity-50">Revoke authorization</button>}</div>)}</div>}
        </section>;
      })}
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
