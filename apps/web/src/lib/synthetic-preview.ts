// Server-only configuration. This is not an authentication or access-control mechanism.
export function syntheticPreviewEnabled() {
  return process.env.JOUS_SYNTHETIC_PREVIEW === "true";
}

const projectId = "22222222-2222-4222-8222-222222222222";
const taskId = "44444444-4444-4444-8444-444444444444";
const project = { id: projectId, name: "Example project", description: "Synthetic project for visual review.", status: "active", created_at: "2025-01-01T00:00:00Z", updated_at: "2025-01-01T00:00:00Z" };
const supply = { logical_model_id: "synthetic-model", supplier_id: "synthetic-supplier", underlying_provider: "synthetic-provider", reported_provider_id: null, route_id: null, execution_count: 1 };
const task = { id: taskId, prompt: "Summarize a sample project", status: "succeeded", execution: { id: "55555555-5555-4555-8555-555555555555", status: "succeeded", response_text: "Synthetic response for visual review.", usage: { input_tokens: 1200, output_tokens: 300 }, usage_status: "AVAILABLE", error_code: null } };

// Read-only, fixed responses: no persistence, provider execution or operational fallback.
export function syntheticResponse(path: string, method: string): { value: unknown; status: number; correlation: null; location: null } | null {
  if (method !== "GET") return null;
  const url = new URL(path, "http://synthetic.invalid");
  if (url.search) return null;
  let value: unknown;
  switch (url.pathname) {
    case "/api/me": value = { user_id: "11111111-1111-4111-8111-111111111111", organization: { id: "33333333-3333-4333-8333-333333333333", name: "Synthetic Development" } }; break;
    case "/api/projects": value = { projects: [project], next_cursor: null }; break;
    case `/api/projects/${projectId}`: value = project; break;
    case "/api/overview": value = { project_count: 1, projects_truncated: false, task_count: 1, tasks_truncated: false, execution_count: 1, executions_truncated: false, usage_status: "AVAILABLE", input_tokens: 1200, output_tokens: 300, total_tokens: 1500, economic_status: "COMPUTED", computed_cost_usd: "0.012", cost_bearer: "JOUS_BORNE", evidence_truncated: false, models_truncated: false, providers_truncated: false, model_mix: [{ logical_model_id: supply.logical_model_id, execution_count: 1 }], provider_mix: [supply], recent_projects: [{ project_id: projectId, project_name: project.name, created_at: project.created_at }] }; break;
    case `/api/projects/${projectId}/economics`: value = { project_id: projectId, task_count: 1, execution_count: 1, usage_status: "AVAILABLE", usage_event_count: 1, input_tokens: 1200, output_tokens: 300, total_tokens: 1500, economic_status: "COMPUTED", computed_cost_usd: "0.012", cost_bearer: "JOUS_BORNE", receipt_count: 1, executed_supply: [supply] }; break;
    case "/api/providers/openai/connections": value = { connections: [] }; break;
    case `/api/projects/${projectId}/tasks/options`: value = { routes: [{ route_id: "synthetic", logical_model_id: "synthetic-model", real_execution_eligible: false }], execution_available: false }; break;
    case `/api/projects/${projectId}/tasks`: value = { tasks: [{ id: taskId, prompt_preview: task.prompt, status: task.status }], next_cursor: null }; break;
    case `/api/projects/${projectId}/tasks/${taskId}`: value = task; break;
    default: return null;
  }
  return { value, status: 200, correlation: null, location: null };
}
