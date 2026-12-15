import { type AuthSession, apiClient, segment } from "./transport";

export interface ModelItem {
  model_id: string;
  label: string;
  provider: string;
  description: string;
  supports_vision: boolean;
}

export function fetchModels(session: AuthSession): Promise<ModelItem[]> {
  return apiClient(session).get("/models");
}

export interface ModelConfigItem {
  config_id: string;
  scope: "personal" | "organization" | "project";
  project_id: string | null;
  model_id: string;
  display_name: string;
  provider: string;
  model_name: string;
  api_format: "chat_completions" | "responses";
  base_url: string;
  credential_id: string | null;
  context_window: number;
  input_modalities: string[];
  reasoning_efforts: string[];
  is_default: boolean;
  enabled: boolean;
  last_test_status: string | null;
  last_tested_at: string | null;
  created_at: string;
  updated_at: string;
}

export function modelConfigsApi(session: AuthSession) {
  const http = apiClient(session);
  return {
    list: (projectId?: string) =>
      http.get<ModelConfigItem[]>("/model-configs", { project_id: projectId }),
    create: (body: {
      scope?: "personal" | "organization" | "project";
      project_id?: string | null;
      model_id: string;
      display_name: string;
      provider?: string;
      model_name: string;
      api_format?: "chat_completions" | "responses";
      base_url: string;
      credential_id?: string | null;
      context_window?: number;
      input_modalities?: string[];
      reasoning_efforts?: string[];
      is_default?: boolean;
      enabled?: boolean;
    }) => http.post<ModelConfigItem>("/model-configs", body),
    update: (configId: string, body: Partial<ModelConfigItem>) => http.patch<ModelConfigItem>(`/model-configs/${segment(configId)}`, body),
    remove: (configId: string) => http.delete<void>(`/model-configs/${segment(configId)}`),
    test: (configId: string) =>
      http.post<{ ok: boolean; latency_ms?: number; error?: string; status?: string }>(`/model-configs/${segment(configId)}/test`),
  };
}
