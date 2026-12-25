// Deterministic loopback services only. These are NOT Supabase/DB certification.
import { test, expect, type Page } from "@playwright/test";
import http from "node:http";
import { spawn, type ChildProcess } from "node:child_process";
import { createECDH, createHash, createPrivateKey, createPublicKey, sign } from "node:crypto";
const uid = "11111111-1111-4111-8111-111111111111";
const projectId = "22222222-2222-4222-8222-222222222222";
const org = "33333333-3333-4333-8333-333333333333";
const base = "http://127.0.0.1:3009";
// Inert deterministic key: worker restarts must not rotate a cached JWKS kid.
const fixtureD = createHash("sha256").update("Jous V1.1 offline-only test key; never operational").digest();
const fixtureCurve = createECDH("prime256v1"); fixtureCurve.setPrivateKey(fixtureD);
const fixturePoint = fixtureCurve.getPublicKey();
const privateKey = createPrivateKey({ key: { kty: "EC", crv: "P-256", d: fixtureD.toString("base64url"), x: fixturePoint.subarray(1, 33).toString("base64url"), y: fixturePoint.subarray(33).toString("base64url") }, format: "jwk" });
const publicKey = createPublicKey(privateKey);
const jwk = { ...publicKey.export({ format: "jwk" }), alg: "ES256", kid: "offline-v1-1-stable", use: "sig" };
let rejectIdentity = false;
let stalledAuth = "";
let authRequests: string[] = [];
let abortedAuth = 0;
let auth: http.Server; let api: http.Server; let web: ChildProcess;
let projects: { id: string; name: string; description: string | null; status: string; created_at: string; updated_at: string }[] = [];
let providerConnections: { id: string; provider_id: "openai"; authorization_type: "API_KEY"; status: "ACTIVE" | "REVOKED"; validation_status: "NOT_VALIDATED"; credential_version: number; display_label: string | null; created_at: string; updated_at: string; last_validated_at: null; revoked_at: string | null }[] = [];
type TransmissionFixture = { id: string; connection_id: string; provider_id: "openai"; authorization_version: number; purposes: ("OPENAI_INPUT_COUNT" | "OPENAI_RESPONSES_EXECUTION")[]; policy_version: string; created_at: string; revoked_at: string | null };
let transmissionAuthorizations: TransmissionFixture[] = [];
const connectionFixtureId = "55555555-5555-4555-8555-555555555555";
const authorizationFixtureId = "66666666-6666-4666-8666-666666666666";
type EconomicsFixture = { project_id: string; task_count: number; execution_count: number; usage_status: 'AVAILABLE' | 'PARTIAL' | 'UNAVAILABLE'; usage_event_count: number; input_tokens: number | null; output_tokens: number | null; total_tokens: number | null; economic_status: 'NO_EXECUTION' | 'NO_EVIDENCE' | 'INCOMPLETE' | 'UNAVAILABLE' | 'MISSING_PRICING' | 'COMPUTED' | 'PARTIAL'; computed_cost_usd: string | null; cost_bearer: 'JOUS_BORNE' | 'CUSTOMER_DIRECT' | null; receipt_count: number; executed_supply: { logical_model_id: string; supplier_id: string; underlying_provider: string; reported_provider_id: string | null; route_id: string | null; execution_count: number }[] };
let economics: EconomicsFixture;
type OverviewFixture = { project_count: number; projects_truncated: boolean; task_count: number; tasks_truncated: boolean; execution_count: number; executions_truncated: boolean; usage_status: 'AVAILABLE' | 'PARTIAL' | 'UNAVAILABLE'; input_tokens: number | null; output_tokens: number | null; total_tokens: number | null; economic_status: 'NO_EXECUTION' | 'NO_EVIDENCE' | 'INCOMPLETE' | 'UNAVAILABLE' | 'COMPUTED' | 'PARTIAL'; computed_cost_usd: string | null; cost_bearer: 'JOUS_BORNE' | 'CUSTOMER_DIRECT' | null; evidence_truncated: boolean; models_truncated: boolean; providers_truncated: boolean; model_mix: { logical_model_id: string; execution_count: number }[]; provider_mix: { supplier_id: string; underlying_provider: string; reported_provider_id: string | null; execution_count: number }[]; recent_projects: { project_id: string; project_name: string; created_at: string }[] };
let overview: OverviewFixture;
let observations: { method: string; url: string; headers: http.IncomingHttpHeaders; body: string }[] = [];
function token(kid = "offline-v1-1-stable", expired = false) {
  const now = Math.floor(Date.now() / 1000);
  const encode = (x: unknown) => Buffer.from(JSON.stringify(x)).toString("base64url");
  const message = encode({ alg: "ES256", kid, typ: "JWT" }) + "." + encode({ iss: "http://127.0.0.1:8791/auth/v1", sub: uid, aud: "authenticated", role: "authenticated", session_id: uid, is_anonymous: false, iat: now, exp: expired ? now - 3600 : now + 3600 });
  return message + "." + sign("sha256", Buffer.from(message), { key: privateKey, dsaEncoding: "ieee-p1363" }).toString("base64url");
}
function json(res: http.ServerResponse, code: number, value: unknown) { res.writeHead(code, { "content-type": "application/json", "access-control-allow-origin": base, "access-control-allow-headers": "authorization,apikey,content-type,x-client-info,x-supabase-api-version", "access-control-allow-methods": "GET,POST,OPTIONS", "x-request-id": "offline-request-1" }); res.end(JSON.stringify(value)); }
function listen(server: http.Server, port: number) { return new Promise<void>((resolve, reject) => { server.once("error", reject); server.listen(port, "127.0.0.1", resolve); }); }
test.beforeAll(async () => {
  test.setTimeout(120000);
  delete process.env.JOUS_SYNTHETIC_PREVIEW;
  // Only fixture-local origins/keys. No application credential is read.
  Object.assign(process.env, { NEXT_TELEMETRY_DISABLED: "1", NEXT_PUBLIC_SUPABASE_URL: "http://127.0.0.1:8791", NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: "sb_publishable_local_fixture_only", JOUS_API_INTERNAL_ORIGIN: "http://127.0.0.1:8792", JOUS_APP_ORIGIN: base });
  auth = http.createServer(async (req, res) => {
    if (req.method === "OPTIONS") return json(res, 200, {});
    authRequests.push(req.url!);
    if (stalledAuth && req.url?.includes(stalledAuth)) {
      // No response completion: the application must cancel the actual socket.
      res.on("close", () => { abortedAuth++; });
      if (stalledAuth === "jwks") { res.writeHead(200, { "content-type": "application/json" }); res.write('{"keys":'); }
      return;
    }
    const user = { id: uid, aud: "authenticated", role: "authenticated", email: "first@example.test", app_metadata: {}, user_metadata: {}, created_at: new Date().toISOString() };
    if (req.url?.includes("jwks")) return json(res, 200, { keys: [jwk] });
    if (req.url?.includes("/user")) return json(res, 200, user);
    if (req.url?.includes("/logout")) return json(res, 200, {});
    if (req.url?.includes("/token")) {
      let body = ""; for await (const chunk of req) body += chunk;
      if (body.includes("incorrect")) return json(res, 400, { code: "invalid_credentials", msg: "Invalid login credentials" });
      return json(res, 200, { access_token: token(), refresh_token: "offline-refresh-only", token_type: "bearer", expires_in: 3600, user });
    }
    return json(res, 404, {});
  });
  api = http.createServer(async (req, res) => {
    let body = ""; for await (const chunk of req) body += chunk;
    const parsedBody = body && req.url?.startsWith("/api/providers/openai/connections") ? JSON.parse(body) as Record<string, unknown> : null;
    const observedBody = parsedBody && Object.hasOwn(parsedBody, "credential")
      ? JSON.stringify({ ...parsedBody, credential: "[REDACTED]" }) : body;
    observations.push({ method: req.method!, url: req.url!, headers: req.headers, body: observedBody });
    if (!req.headers.authorization?.startsWith("Bearer ey")) return json(res, 401, {});
    if (rejectIdentity) return json(res, 401, { error: { message: "internal_fixture_unmapped_disabled" } });
    const taskBase = "/api/projects/" + projectId + "/tasks";
    if (req.url === "/api/projects/" + projectId + "/economics" && req.method === "GET") return json(res, 200, economics);
    if (req.url === "/api/overview" && req.method === "GET") return json(res, 200, overview);
    if (req.url === "/api/providers/openai/connections" && req.method === "GET") return json(res, 200, { connections: providerConnections });
    const authorizationList = req.url?.match(/^\/api\/providers\/openai\/connections\/([0-9a-f-]+)\/transmission-authorizations$/);
    if (authorizationList && req.method === "GET") {
      if (!providerConnections.some((item) => item.id === authorizationList[1])) return json(res, 404, {});
      return json(res, 200, { authorizations: transmissionAuthorizations.filter((item) => item.connection_id === authorizationList[1]) });
    }
    if (authorizationList && req.method === "POST") {
      if (!providerConnections.some((item) => item.id === authorizationList[1] && item.status === "ACTIVE")) return json(res, 404, {});
      const data = JSON.parse(body) as { purposes: TransmissionFixture["purposes"] };
      const stamp = new Date().toISOString();
      transmissionAuthorizations = transmissionAuthorizations.map((item) => item.connection_id === authorizationList[1] && item.revoked_at === null ? { ...item, revoked_at: stamp } : item);
      const result: TransmissionFixture = { id: authorizationFixtureId, connection_id: authorizationList[1], provider_id: "openai", authorization_version: transmissionAuthorizations.length + 1, purposes: data.purposes, policy_version: "jous.openai.data-transmission.v1", created_at: stamp, revoked_at: null };
      transmissionAuthorizations = [result, ...transmissionAuthorizations]; return json(res, 201, result);
    }
    const authorizationRevoke = req.url?.match(/^\/api\/providers\/openai\/connections\/transmission-authorizations\/([0-9a-f-]+)\/revoke$/);
    if (authorizationRevoke && req.method === "POST") {
      const found = transmissionAuthorizations.find((item) => item.id === authorizationRevoke[1]);
      if (!found) return json(res, 404, {});
      const result = { ...found, revoked_at: new Date().toISOString() };
      transmissionAuthorizations = transmissionAuthorizations.map((item) => item.id === result.id ? result : item); return json(res, 200, result);
    }
    if (req.url === "/api/providers/openai/connections" && req.method === "POST") {
      const data = JSON.parse(body); const stamp = new Date().toISOString();
      const value = { id: "55555555-5555-4555-8555-555555555555", provider_id: "openai" as const,
        authorization_type: "API_KEY" as const, status: "ACTIVE" as const, validation_status: "NOT_VALIDATED" as const,
        credential_version: 1, display_label: data.display_label, created_at: stamp, updated_at: stamp,
        last_validated_at: null, revoked_at: null };
      providerConnections = [value]; return json(res, 201, value);
    }
    const rotate = req.url?.match(/^\/api\/providers\/openai\/connections\/([0-9a-f-]+)\/credential$/);
    if (rotate && req.method === "PUT") {
      providerConnections = providerConnections.map((item) => ({ ...item, credential_version: item.credential_version + 1 }));
      return json(res, 200, providerConnections[0]);
    }
    const revoke = req.url?.match(/^\/api\/providers\/openai\/connections\/([0-9a-f-]+)\/revoke$/);
    if (revoke && req.method === "POST") {
      providerConnections = providerConnections.map((item) => ({ ...item, status: "REVOKED", revoked_at: new Date().toISOString() }));
      return json(res, 200, providerConnections[0]);
    }
    if (req.url === taskBase + "/options") return json(res, 200, { routes: [{ route_id: "offline-fixture", logical_model_id: "offline-fixture", real_execution_eligible: false }], execution_available: false });
    if (req.url === taskBase && req.method === "GET") return json(res, 200, { tasks: [], next_cursor: null });
    if (req.url === "/api/me") return json(res, 200, { user_id: uid, organization: { id: org, name: "First organization" } });
    if (req.url === "/api/projects" && req.method === "POST") {
      const data = JSON.parse(body); const stamp = new Date().toISOString();
      const project = { id: projectId, name: data.name, description: data.description, status: "active", created_at: stamp, updated_at: stamp };
      projects = [project]; return json(res, 201, project);
    }
    if (req.url?.startsWith("/api/projects?after=bad")) return json(res, 422, {});
    if (req.url === "/api/projects") return json(res, 200, { projects, next_cursor: null });
    if (req.url === "/api/projects/" + projectId && projects.length) return json(res, 200, projects[0]);
    return json(res, 404, { error: { message: "Resource unavailable" } });
  });
  await listen(auth, 8791); await listen(api, 8792);
  // The supported Next server runs in a fixture-owned Node child so Next's
  // require hooks cannot alter Playwright's own TypeScript loader.
  const serverSource = `
    // Match a normal CLI launch: -e belongs only to this fixture wrapper.
    process.execArgv = [];
    process.argv = [process.execPath, require.resolve('next/dist/bin/next'), 'dev', '--hostname', '127.0.0.1', '--port', '3009'];
    process.on('message', message => {
      if (message !== 'close') return;
      const deadline = setTimeout(() => process.exit(1), 15000); deadline.unref();
      process.emit('SIGTERM', 'SIGTERM');
    });
    require('next/dist/bin/next');
  `;
  web = spawn(process.execPath, ['-e', serverSource], { cwd: process.cwd(), env: { ...process.env }, stdio: ['ignore', 'pipe', 'pipe', 'ipc'] });
  let startupLog = "";
  for (const stream of [web.stdout, web.stderr]) stream?.on("data", data => { startupLog = (startupLog + data.toString()).slice(-2000); });
  await expect.poll(async () => {
    if (web.exitCode !== null) throw new Error('Next fixture exited before readiness: ' + startupLog);
    try { return (await fetch(base + '/login', { signal: AbortSignal.timeout(3000) })).status; } catch { return 0; }
  }, { timeout: 90000 }).toBe(200);
});
test.afterAll(async () => {
  test.setTimeout(30000);
  if (web && web.exitCode === null && web.connected) {
    const exited = new Promise<number | null>(resolve => web.once('exit', resolve));
    web.send('close');
    expect(await exited, 'Next CLI must close its owned server process').toBe(0);
  }
  await Promise.all([auth, api].filter(Boolean).map((s) => new Promise<void>((resolve) => { s.close(() => resolve()); s.closeAllConnections(); })));
});
test.beforeEach(async ({ page }) => { projects = []; providerConnections = []; transmissionAuthorizations = []; observations = []; rejectIdentity = false; stalledAuth = ""; authRequests = []; abortedAuth = 0;
  economics = { project_id: projectId, task_count: 0, execution_count: 0, usage_status: 'UNAVAILABLE', usage_event_count: 0, input_tokens: null, output_tokens: null, total_tokens: null, economic_status: 'NO_EXECUTION', computed_cost_usd: null, cost_bearer: null, receipt_count: 0, executed_supply: [] };
  overview = { project_count: 0, projects_truncated: false, task_count: 0, tasks_truncated: false, execution_count: 0, executions_truncated: false, usage_status: 'UNAVAILABLE', input_tokens: null, output_tokens: null, total_tokens: null, economic_status: 'NO_EXECUTION', computed_cost_usd: null, cost_bearer: null, evidence_truncated: false, models_truncated: false, providers_truncated: false, model_mix: [], provider_mix: [], recent_projects: [] };
  await page.route("**/*", (route) => { const u = new URL(route.request().url()); return ["127.0.0.1", "localhost"].includes(u.hostname) ? route.continue() : route.abort(); }); });
async function login(page: Page) { await page.goto("/login"); await page.getByLabel("Email address").fill("first@example.test"); await page.getByLabel("Password", { exact: true }).fill("offline-fixture-only"); await page.getByRole("button", { name: "Sign in", exact: true }).click(); await expect(page).toHaveURL(/\/projects$/); }

test('preview is off by default and browser state cannot enable it', async ({ page }) => {
  await page.context().addCookies([{ name: 'JOUS_SYNTHETIC_PREVIEW', value: 'true', url: base }]);
  await page.goto('/overview?JOUS_SYNTHETIC_PREVIEW=true');
  await expect(page).toHaveURL(/\/login/);
  await expect(page.getByText('Development â€¢ Synthetic Data')).toHaveCount(0);
  await login(page);
  await expect(page.getByText('Development â€¢ Synthetic Data')).toHaveCount(0);
  await expect(page.getByText('First organization')).toBeVisible();
});

test("unauthenticated redirects and invalid sign-in fails safely", async ({ page }) => {
  await page.goto("/projects"); await expect(page).toHaveURL(/\/login$/);
  await page.goto("/providers"); await expect(page).toHaveURL(/\/login$/);
  await page.goto("/"); await expect(page).toHaveURL(/\/login$/);
  await page.getByLabel("Email address").fill("first@example.test"); await page.getByLabel("Password", { exact: true }).fill("incorrect"); await page.getByRole("button", { name: "Sign in", exact: true }).click(); await expect(page.locator('form [role="alert"]')).toHaveText("We couldn't sign you in. Check your details and try again.");
});
test("authenticated root opens truthful Overview with only implemented navigation", async ({ page }) => {
  await login(page); await page.goto("/"); await expect(page).toHaveURL(/\/overview$/);
  await expect(page.getByRole("heading", { name: "Overview", exact: true })).toBeVisible();
  await expect(page.getByText("Organize your AI work")).toBeVisible();
  await expect(page.getByText(/\$0/)).toHaveCount(0);
  await expect(page.getByRole("link", { name: "Overview", exact: true })).toHaveAttribute("aria-current", "page");
  await expect(page.getByRole("link", { name: "Projects", exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: "Providers", exact: true })).toBeVisible();
  for (const hidden of ["Usage", "Spend", "Savings", "Rewards", "Settings"]) {
    await expect(page.getByRole("link", { name: hidden, exact: true })).toHaveCount(0);
  }
  expect(observations.some((request) => request.url === "/api/overview")).toBe(true);
});
test("Providers manages OpenAI credentials without exposing secret or adding fake integrations", async ({ page }) => {
  const sentinel = "JOUS_TEST_SECRET_DO_NOT_USE_A1b2C3d4";
  await login(page); await page.getByRole("link", { name: "Providers", exact: true }).click();
  await expect(page).toHaveURL(/\/providers$/);
  await expect(page.getByRole("heading", { name: "Providers", exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "OpenAI", exact: true })).toBeVisible();
  for (const unimplemented of ["Anthropic", "Gemini", "Savings", "Rewards", "Usage", "Spend", "Settings"]) {
    await expect(page.getByText(unimplemented, { exact: true })).toHaveCount(0);
  }
  await expect(page.getByRole("link", { name: "Providers", exact: true })).toHaveAttribute("aria-current", "page");
  await page.getByRole("button", { name: "Connect OpenAI" }).click();
  const field = page.getByLabel("OpenAI API credential");
  await expect(field).toHaveAttribute("type", "password");
  await field.fill(sentinel); await page.getByRole("button", { name: "Save connection" }).click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await expect(page.getByText(/has not been contacted to validate/)).toBeVisible();
  await expect(page.getByLabel("OpenAI API credential")).toHaveCount(0);
  expect(await page.locator("body").innerText()).not.toContain(sentinel);
  const sentRequest = observations.find((item) => item.url === "/api/providers/openai/connections" && item.method === "POST");
  expect(sentRequest?.body).not.toContain(sentinel);
  expect(sentRequest?.body).toContain("[REDACTED]");
  await page.getByRole("button", { name: "Replace credential" }).click();
  await page.getByLabel("OpenAI API credential").fill(sentinel);
  await page.getByRole("button", { name: "Replace credential", exact: true }).last().click();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Disconnect" }).click();
  await expect(page.getByRole("button", { name: "Connect OpenAI" })).toBeVisible();
  await expect(page.getByText(/This OpenAI connection is disconnected/)).toBeVisible();
  expect(await page.locator("body").innerText()).not.toContain(sentinel);
});
test("Overview preserves partial evidence and computed-cost provenance", async ({ page }) => {
  await login(page);
  overview = { ...overview, project_count: 1, task_count: 2, execution_count: 2, usage_status: "PARTIAL",
    input_tokens: 25, output_tokens: 9, total_tokens: 34, economic_status: "INCOMPLETE" };
  await page.goto("/overview");
  await expect(page.getByText("Usage evidence is partial.")).toBeVisible();
  await expect(page.getByText("34", { exact: true })).toBeVisible();
  await expect(page.getByText("Economic evidence is incomplete.")).toBeVisible();
  await expect(page.getByText(/\$0/)).toHaveCount(0);
  overview = { ...overview, usage_status: "AVAILABLE", economic_status: "COMPUTED", computed_cost_usd: "1.25",
    model_mix: [{ logical_model_id: "logical.text.v1", execution_count: 2 }],
    provider_mix: [{ supplier_id: "supplier", underlying_provider: "provider", reported_provider_id: null, execution_count: 2 }] };
  await page.reload();
  await expect(page.getByText("$1.25", { exact: true })).toBeVisible();
  await expect(page.getByText(/not a provider invoice amount/)).toBeVisible();
  await expect(page.getByText("logical.text.v1")).toBeVisible();
  await expect(page.getByText("supplier / provider")).toBeVisible();
});
test("sign in, create My First Project, reopen workspace and sign out", async ({ page }) => {
  await login(page); await page.getByLabel("Project name").fill("My First Project"); await page.getByLabel("Description", { exact: false }).fill("Our first focused workspace"); const [created] = await Promise.all([page.waitForResponse((r) => r.url().endsWith("/api/projects") && r.request().method() === "POST"), page.getByRole("button", { name: "Create project", exact: true }).click()]);
  expect(created.status()).toBe(201);
  // The first workspace route may still be compiling in the dev-server fixture.
  await expect(page).toHaveURL(new RegExp(projectId), { timeout: 15000 }); await expect(page.getByRole("heading", { name: "My First Project", exact: true })).toBeVisible();
  await expect(page.getByText("Execution is not enabled")).toBeVisible();
  await expect(page.getByText("Supplier admission is still pending. No task will be dispatched.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Economic evidence" })).toBeVisible();
  await expect(page.getByText("No execution yet")).toBeVisible();
  await expect(page.getByText(/\$0/)).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: "Tasks are unavailable. Your project is still saved." })).toHaveCount(0);
  expect(observations.some((request) => request.url.endsWith("/tasks/options"))).toBe(true);
  expect(observations.some((request) => request.url.endsWith("/tasks"))).toBe(true);
  await expect(page.getByRole("button", { name: "Run task" })).toBeDisabled(); await expect(page.getByText("Our first focused workspace")).toBeVisible();
  await page.getByRole("link", { name: "Projects" }).click(); await page.getByRole("link", { name: /My First Project/ }).click(); await expect(page).toHaveURL(new RegExp(projectId));
  await page.getByRole("button", { name: "Sign out" }).click(); await expect(page).toHaveURL(/\/login$/); await page.goto("/projects"); await expect(page).toHaveURL(/\/login$/);
});
test("restricted API paths, methods and missing identity deny", async ({ request }) => {
  expect((await request.get("/api/me")).status()).toBe(401);
  expect((await request.get("/api/overview")).status()).toBe(401);
  expect((await request.get("/api/admin")).status()).toBe(404);
  expect((await request.get("/api/projects/" + projectId + "/economics")).status()).toBe(401);
  expect((await request.post("/api/me", { data: {} })).status()).toBe(404);
  expect((await request.delete("/api/projects")).status()).toBe(405);
  expect(observations).toHaveLength(0);
});
test("Origin, JSON, size and tenant query protections", async ({ page }) => {
  await login(page); const client = page.request;
  expect((await client.post("/api/projects", { data: { name: "Blocked" } })).status()).toBe(403);
  expect((await client.post("/api/projects", { headers: { origin: "https://other.invalid" }, data: { name: "Blocked" } })).status()).toBe(403);
  expect((await client.post("/api/projects", { headers: { origin: base, "sec-fetch-site": "cross-site" }, data: { name: "Blocked" } })).status()).toBe(403);
  expect((await client.post("/api/projects", { headers: { origin: base, "content-type": "text/plain" }, data: "Blocked" })).status()).toBe(415);
  expect((await client.post("/api/projects", { headers: { origin: base, "content-type": "application/json" }, data: "x".repeat(16385) })).status()).toBe(413);
  expect((await client.get("/api/projects?organization_id=other")).status()).toBe(422);
  expect(observations.filter((x) => x.method === "POST")).toHaveLength(0);
});
test("API forwards its session bearer only and preserves safe correlation", async ({ page }) => {
  await login(page); const result = await page.request.post("/api/projects", { headers: { origin: base, authorization: "Bearer browser-spoof", "x-organization-id": "spoof", "x-unapproved": "private" }, data: { name: "My First Project", description: null } });
  expect(result.status()).toBe(201); expect(result.headers()["x-request-id"]).toBe("offline-request-1"); expect(result.headers()["cache-control"]).toBe("private, no-store");
  const request = observations.find((x) => x.method === "POST")!;
  expect(request.headers.authorization).not.toContain("browser-spoof"); expect(request.headers.authorization).toMatch(/^Bearer ey/);
  expect(request.headers.cookie).toBeUndefined(); expect(request.headers["x-organization-id"]).toBeUndefined(); expect(request.headers["x-unapproved"]).toBeUndefined();
  await page.goto("/projects/44444444-4444-4444-8444-444444444444"); await expect(page.getByRole("heading", { name: "Project unavailable" })).toBeVisible();
});
test("responsive workspace shell has no fake economics", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 }); await login(page);
  await page.getByLabel("Project name").fill("My First Project"); await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByRole("heading", { name: "My First Project", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(page.getByPlaceholder("Task execution will be available when an eligible AI route is active.")).toBeDisabled();
  await expect(page.getByText(/\$0|Savings:|Rewards:/)).toHaveCount(0);
});

test("partial project evidence stays partial and has no computed amount", async ({ page }) => {
  economics = { project_id: projectId, task_count: 2, execution_count: 2, usage_status: 'PARTIAL', usage_event_count: 2, input_tokens: 41, output_tokens: null, total_tokens: null, economic_status: 'INCOMPLETE', computed_cost_usd: null, cost_bearer: null, receipt_count: 1, executed_supply: [{ logical_model_id: 'jous.text.general.v1', supplier_id: 'supplier-one', underlying_provider: 'provider-one', reported_provider_id: null, route_id: 'route-one', execution_count: 2 }] };
  await login(page); await page.getByLabel("Project name").fill("My First Project"); await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByText("Usage partial")).toBeVisible();
  await expect(page.getByText("Economic evidence incomplete")).toBeVisible();
  await expect(page.getByText("41", { exact: true })).toBeVisible();
  await expect(page.getByText("Computed from available usage")).toHaveCount(0);
  await expect(page.getByText(/Savings|Rewards|Reconciled cost|Customer price/)).toHaveCount(0);
  await expect(page.getByText(/\$0/)).toHaveCount(0);
});

test("execution without usage evidence shows unavailable evidence, not zero", async ({ page }) => {
  economics = { project_id: projectId, task_count: 1, execution_count: 1, usage_status: 'UNAVAILABLE', usage_event_count: 0, input_tokens: null, output_tokens: null, total_tokens: null, economic_status: 'NO_EVIDENCE', computed_cost_usd: null, cost_bearer: null, receipt_count: 0, executed_supply: [] };
  await login(page); await page.getByLabel("Project name").fill("My First Project"); await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByText("Usage unavailable")).toBeVisible();
  await expect(page.getByText("No economic evidence")).toBeVisible();
  await expect(page.getByText(/\$0|Savings|Rewards|Reconciled cost|Customer price/)).toHaveCount(0);
});

test("usage without a computed receipt shows tokens but no dollar amount", async ({ page }) => {
  economics = { project_id: projectId, task_count: 1, execution_count: 1, usage_status: 'AVAILABLE', usage_event_count: 1, input_tokens: 10, output_tokens: 4, total_tokens: 14, economic_status: 'NO_EVIDENCE', computed_cost_usd: null, cost_bearer: null, receipt_count: 0, executed_supply: [{ logical_model_id: 'jous.text.general.v1', supplier_id: 'supplier-one', underlying_provider: 'provider-one', reported_provider_id: null, route_id: 'route-one', execution_count: 1 }] };
  await login(page); await page.getByLabel("Project name").fill("My First Project"); await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByText("Usage complete")).toBeVisible();
  await expect(page.getByText("Input tokens")).toBeVisible();
  await expect(page.getByText("No economic evidence")).toBeVisible();
  await expect(page.getByText(/\$0|Savings|Rewards|Reconciled cost|Customer price/)).toHaveCount(0);
});

test("complete computed project evidence shows provenance and executed supply only", async ({ page }) => {
  economics = { project_id: projectId, task_count: 1, execution_count: 1, usage_status: 'AVAILABLE', usage_event_count: 1, input_tokens: 10, output_tokens: 2, total_tokens: 12, economic_status: 'COMPUTED', computed_cost_usd: '0.000012', cost_bearer: 'JOUS_BORNE', receipt_count: 1, executed_supply: [{ logical_model_id: 'jous.text.general.v1', supplier_id: 'supplier-one', underlying_provider: 'provider-one', reported_provider_id: null, route_id: 'route-one', execution_count: 1 }] };
  await login(page); await page.getByLabel("Project name").fill("My First Project"); await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByText("$0.000012", { exact: true })).toBeVisible();
  await expect(page.getByText("this is not a provider invoice amount.")).toBeVisible();
  await expect(page.getByText("jous.text.general.v1")).toBeVisible();
  await expect(page.getByText("supplier-one", { exact: false })).toBeVisible();
  await expect(page.getByText(/Savings|Rewards|Reconciled cost|Customer price|Provider-reported cost/)).toHaveCount(0);
});

test("customer-direct computed economics is labeled as Jous reference cost", async ({ page }) => {
  economics = { project_id: projectId, task_count: 1, execution_count: 1, usage_status: 'AVAILABLE',
    usage_event_count: 1, input_tokens: 10, output_tokens: 2, total_tokens: 12,
    economic_status: 'COMPUTED', computed_cost_usd: '0.000012', cost_bearer: 'CUSTOMER_DIRECT',
    receipt_count: 1, executed_supply: [{ logical_model_id: 'jous.text.general.v1',
      supplier_id: 'openai', underlying_provider: 'openai', reported_provider_id: 'openai',
      route_id: 'openai.gpt-6-2-sol.customer-direct.v1', execution_count: 1 }] };
  overview = { ...overview, execution_count: 1, usage_status: 'AVAILABLE', input_tokens: 10,
    output_tokens: 2, total_tokens: 12, economic_status: 'COMPUTED',
    computed_cost_usd: '0.000012', cost_bearer: 'CUSTOMER_DIRECT' };
  await login(page); await page.getByLabel("Project name").fill("My First Project");
  await page.getByRole("button", { name: "Create project", exact: true }).click();
  await expect(page.getByText("Jous reference cost")).toBeVisible();
  await expect(page.getByText(/not your provider invoice or negotiated cost/)).toBeVisible();
  await page.goto("/overview");
  await expect(page.getByText("Jous reference cost")).toBeVisible();
  await expect(page.getByText(/not your provider invoice or negotiated cost/)).toBeVisible();
});

async function fixtureSession(page: Page, expired = false, kid = "offline-v1-1-stable") {
  const session = { access_token: token(kid, expired), refresh_token: "offline-refresh-only", token_type: "bearer", expires_in: 3600, expires_at: Math.floor(Date.now() / 1000) + (expired ? -3600 : 3600), user: { id: uid } };
  await page.context().addCookies([{ name: "sb-127-auth-token", value: "base64-" + Buffer.from(JSON.stringify(session)).toString("base64url"), url: base, sameSite: "Lax" }]);
}
test("external session with rejected Jous identity has stable generic recovery and sign out", async ({ page }) => {
  rejectIdentity = true;
  await login(page);
  await expect(page.getByRole("heading", { name: "Workspace access unavailable" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out", exact: true })).toBeVisible();
  await expect(page.getByLabel("Project name")).toHaveCount(0);
  await expect(page.getByText(/internal_fixture|unmapped|disabled|First organization/)).toHaveCount(0);
  await page.goto("/login");
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("heading", { name: "Workspace access unavailable" })).toBeVisible();
  await page.goto("/projects/" + projectId);
  await expect(page.getByRole("heading", { name: "Workspace access unavailable" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Run task" })).toHaveCount(0);
  expect(observations.length).toBeLessThan(8); // Reaching stable UI must not hide a redirect cycle.
  await page.getByRole("button", { name: "Sign out", exact: true }).click();
  await expect(page).toHaveURL(/\/login$/);
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeVisible();
});
for (const operation of ["token", "jwks"]) {
  test(`stalled auth ${operation} cancels transport, denies unsafe bridge and never calls FastAPI or retries`, async ({ page }) => {
    await fixtureSession(page, operation === "token", operation === "jwks" ? "uncached-stall-key" : undefined);
    stalledAuth = operation;
    const started = Date.now();
    const response = await page.request.post("/api/projects", { headers: { origin: base }, data: { name: "Never created" } });
    expect([401, 503]).toContain(response.status());
    expect(Date.now() - started).toBeLessThan(6500);
    await expect.poll(() => abortedAuth, { timeout: 1500 }).toBe(1);
    expect(authRequests.filter(url => url.includes(operation))).toHaveLength(1);
    expect(observations).toHaveLength(0);
    const message = await response.text();
    expect(message).not.toMatch(/8791|8792|refresh|offline|Bearer|127\.0\.0\.1/);
    expect(response.headers()["cache-control"]).toBe("private, no-store");
  });
}
test("stalled browser sign in aborts and returns a generic usable form", async ({ page }) => {
  await page.goto("/login"); stalledAuth = "token";
  await page.getByLabel("Email address").fill("first@example.test");
  await page.getByLabel("Password", { exact: true }).fill("offline-fixture-only");
  const started = Date.now();
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.locator('form [role="alert"]')).toHaveText("We couldn't sign you in. Check your details and try again.", { timeout: 6500 });
  expect(Date.now() - started).toBeLessThan(6500);
  await expect.poll(() => abortedAuth, { timeout: 1500 }).toBe(1);
  expect(authRequests.filter(url => url.includes("token"))).toHaveLength(1);
  expect(observations).toHaveLength(0);
  await expect(page.getByRole("button", { name: "Sign in", exact: true })).toBeEnabled();
});
test("server page navigation with stalled refresh is bounded and fails closed", async ({ page }) => {
  await fixtureSession(page, true); stalledAuth = "token";
  const started = Date.now();
  await page.goto("/projects");
  await expect(page.getByRole("heading", { name: "Workspace access unavailable" })).toBeVisible({ timeout: 15000 });
  expect(Date.now() - started).toBeLessThan(15000);
  expect(observations).toHaveLength(0);
  expect(abortedAuth).toBeGreaterThan(0);
  await expect(page.getByLabel("Project name")).toHaveCount(0);
});
test("OpenAI transmission authorization requires explicit purpose consent and supports list, grant and revoke", async ({ page, request }) => {
  const stamp = new Date().toISOString();
  providerConnections = [{ id: connectionFixtureId, provider_id: "openai", authorization_type: "API_KEY", status: "ACTIVE", validation_status: "NOT_VALIDATED", credential_version: 1, display_label: "Team OpenAI", created_at: stamp, updated_at: stamp, last_validated_at: null, revoked_at: null }];
  await expect((await request.post(`/api/providers/openai/connections/${connectionFixtureId}/transmission-authorizations`, { headers: { origin: base }, data: { purposes: ["OPENAI_INPUT_COUNT"] } })).status()).toBe(401);
  await fixtureSession(page); await page.goto("/providers");
  await expect(page.getByText("No transmission authorization. No customer data may be sent under this connection.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Grant selected authorization" })).toBeDisabled();
  await page.getByLabel("OpenAI input count").check();
  await page.getByLabel("OpenAI Responses execution").check();
  await page.getByRole("button", { name: "Grant selected authorization" }).click();
  await expect(page.getByText(/Active authorization.*v1/)).toBeVisible();
  const grant = observations.find((item) => item.url === `/api/providers/openai/connections/${connectionFixtureId}/transmission-authorizations` && item.method === "POST");
  expect(grant?.body).toBe(JSON.stringify({ purposes: ["OPENAI_INPUT_COUNT", "OPENAI_RESPONSES_EXECUTION"] }));
  expect(grant?.headers.authorization).toMatch(/^Bearer /);
  await page.getByRole("button", { name: "Revoke authorization" }).click();
  await expect(page.getByText(/Revoked authorization.*v1/)).toBeVisible();
  expect(observations.some((item) => item.url === `/api/providers/openai/connections/transmission-authorizations/${authorizationFixtureId}/revoke` && item.method === "POST")).toBe(true);
  expect((await page.request.post("/api/providers/openai/connections/77777777-7777-4777-8777-777777777777/transmission-authorizations", { headers: { origin: base }, data: { purposes: ["OPENAI_INPUT_COUNT"] } })).status()).toBe(404);
  expect((await page.request.get("/api/providers/openai/connections/77777777-7777-4777-8777-777777777777/transmission-authorizations")).status()).toBe(404);
  expect((await page.request.post(`/api/providers/openai/connections/${connectionFixtureId}/transmission-authorizations`, { data: { purposes: ["OPENAI_RESPONSES_EXECUTION"] } })).status()).toBe(403);
});
