import { test, expect } from '@playwright/test';
import { spawn, type ChildProcess } from 'node:child_process';

let server: ChildProcess;
const base = 'http://127.0.0.1:3015';
test.beforeAll(async () => {
  test.setTimeout(120000);
  const env: NodeJS.ProcessEnv = { ...process.env, JOUS_SYNTHETIC_PREVIEW: 'true', JOUS_API_INTERNAL_ORIGIN: 'http://127.0.0.1:1', NEXT_TELEMETRY_DISABLED: '1' };
  for (const key of Object.keys(env)) if ((key.startsWith('JOUS_') && key !== 'JOUS_SYNTHETIC_PREVIEW' && key !== 'JOUS_API_INTERNAL_ORIGIN') || key.startsWith('NEXT_PUBLIC_SUPABASE_')) delete env[key];
  server = spawn(process.execPath, [require.resolve('next/dist/bin/next'), 'dev', '--hostname', '127.0.0.1', '--port', '3015'], { env, cwd: process.cwd(), stdio: 'ignore' });
  await expect.poll(async () => { try { return (await fetch(base + '/overview', { signal: AbortSignal.timeout(3000) })).status; } catch { return 0; } }, { timeout: 90000 }).toBe(200);
});
test.afterAll(async () => { if (server && server.exitCode === null) { server.kill(); await new Promise<void>(resolve => { server.once('exit', () => resolve()); setTimeout(resolve, 5000); }); } });
test('synthetic application remains read-only and fails closed', async ({ page, request }) => {
  await page.route('**/*', route => ['127.0.0.1', 'localhost'].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort());
  await page.goto('/overview');
  await expect(page.getByText('Development • Synthetic Data')).toBeVisible();
  await expect(page.getByText('Synthetic Development')).toBeVisible();
  await expect(page.getByText('$0.012')).toBeVisible();
  await page.getByRole('link', { name: 'Projects', exact: true }).first().click();
  await expect(page.getByText('Example project')).toBeVisible();
  await page.getByRole('link', { name: /Example project/ }).click();
  await expect(page.getByRole('heading', { name: 'Economic evidence' })).toBeVisible();
  await expect(page.getByText('$0.012')).toBeVisible();
  await expect(page.getByText('Synthetic response for visual review.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Run task' })).toBeDisabled();
  await page.goto('/providers');
  await expect(page.getByText('SYNTHETIC PROVIDER STATE')).toBeVisible();
  await expect(page.getByLabel('OpenAI API credential')).toHaveCount(0);
  for (const path of ['/api/providers/openai/connections', '/api/projects', '/api/projects/22222222-2222-4222-8222-222222222222/tasks']) {
    expect((await request.post(path, { data: {} })).status()).toBe(404);
  }
  expect((await request.get('/api/not-a-real-route')).status()).toBe(404);
  expect((await request.get('/api/projects/99999999-9999-4999-8999-999999999999')).status()).toBe(404);
  expect((await request.get('/api/me')).status()).toBe(200);
});
test('synthetic provider preview never exposes transmission consent or sends provider requests', async ({ page, request }) => {
  await page.route('**/*', route => ['127.0.0.1', 'localhost'].includes(new URL(route.request().url()).hostname) ? route.continue() : route.abort());
  await page.goto('/providers');
  await expect(page.getByText('SYNTHETIC PROVIDER STATE')).toBeVisible();
  await expect(page.getByLabel('OpenAI API credential')).toHaveCount(0);
  await expect(page.getByText('Customer transmission authorization')).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Grant selected authorization' })).toHaveCount(0);
  expect((await request.get('/api/providers/openai/connections')).status()).toBe(200);
  expect((await request.post('/api/providers/openai/connections/55555555-5555-4555-8555-555555555555/transmission-authorizations', { headers: { origin: base }, data: { purposes: ['OPENAI_INPUT_COUNT'] } })).status()).toBe(404);
});
