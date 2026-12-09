// Admin-editable configuration (backend/routers/admin_config.py). The form is described by the
// server - labels, kinds, bounds - so adding a setting there needs no change here.

import { api } from "./client";

export type ConfigKind = "text" | "textarea" | "secret" | "bool" | "int" | "float" | "select";

export interface SecretValue {
  is_set: boolean;
  preview: string;
}

export type ConfigValue = string | number | boolean | SecretValue;

export interface ConfigField {
  key: string;
  label: string;
  kind: ConfigKind;
  help: string;
  options: string[];
  min: number | null;
  max: number | null;
  placeholder: string;
  /** "reindex": changing it makes existing document vectors unusable until they are re-indexed. */
  impact: "live" | "reindex";
  /** "db": saved by an Admin; "env": still the environment value. */
  source: "db" | "env";
  value: ConfigValue;
}

export interface ConfigGroup {
  id: string;
  title: string;
  description: string;
  fields: ConfigField[];
}

export interface ConfigResponse {
  groups: ConfigGroup[];
}

export interface ConfigUpdate {
  values: Record<string, string | number | boolean>;
  clear: string[];
  reset: string[];
}

export interface ConfigUpdateResponse {
  changed: string[];
  config: ConfigResponse;
}

export const adminConfigApi = {
  get: () => api.get<ConfigResponse>("/admin/config"),
  update: (payload: ConfigUpdate) => api.put<ConfigUpdateResponse>("/admin/config", payload),
};

export function isSecretValue(value: ConfigValue): value is SecretValue {
  return typeof value === "object" && value !== null && "is_set" in value;
}
