import { defineConfig } from '@playwright/test';
import { tmpdir } from 'node:os';
import path from 'node:path';
export default defineConfig({ testDir: './tests', testMatch: 'preview.spec.ts', workers: 1, timeout: 45000, globalTimeout: 240000, reporter: 'list', outputDir: path.join(tmpdir(), 'jous-preview-results'), use: { baseURL: 'http://127.0.0.1:3015', channel: 'msedge', trace: 'off' } });
