import { useCallback, useEffect, useMemo, useState } from "react";
import {
  adminConfigApi,
  isSecretValue,
  type ConfigField,
  type ConfigGroup,
  type ConfigResponse,
} from "../../api/adminConfig";
import { AdminPageHeader } from "../../components/admin/AdminPageHeader";
import { AlertIcon, CheckIcon, LoaderIcon } from "../../components/Icons";

type DraftValue = string | number | boolean;

interface EmbeddingPreset {
  label: string;
  hint: string;
  values: Record<string, DraftValue>;
}

// Switching embedding model also needs a new Qdrant collection, so each preset carries one.
const EMBEDDING_PRESETS: EmbeddingPreset[] = [
  {
    label: "bge-m3 (tự host)",
    hint: "Miễn phí, tiếng Việt tốt. Cần service embeddings trong docker-compose.",
    values: {
      embedding_provider: "local",
      embedding_model: "BAAI/bge-m3",
      embedding_dimensions: 1024,
      embedding_query_prefix: "",
      embedding_document_prefix: "",
      qdrant_collection: "salesmate_documents_bge_m3",
    },
  },
  {
    label: "OpenAI text-embedding-3-small",
    hint: "Dùng OpenAI API key ở tab LLM. Số chiều tối đa 1536.",
    values: {
      embedding_provider: "openai",
      embedding_model: "text-embedding-3-small",
      embedding_dimensions: 1536,
      embedding_query_prefix: "",
      embedding_document_prefix: "",
      qdrant_collection: "salesmate_documents_openai",
    },
  },
  {
    label: "Gemini embedding",
    hint: "Cần Gemini API key còn credit.",
    values: {
      embedding_provider: "gemini",
      embedding_model: "gemini-embedding-001",
      embedding_dimensions: 768,
      embedding_query_prefix: "",
      embedding_document_prefix: "",
      qdrant_collection: "salesmate_documents",
    },
  },
];

const EMBEDDING_IDENTITY_KEYS = ["embedding_provider", "embedding_model", "embedding_dimensions"];

function sameValue(a: unknown, b: unknown): boolean {
  return a === b;
}

export function ConfigPage() {
  const [config, setConfig] = useState<ConfigResponse | null>(null);
  const [loadFailed, setLoadFailed] = useState(false);
  const [activeId, setActiveId] = useState("llm");
  const [draft, setDraft] = useState<Record<string, DraftValue>>({});
  const [clearKeys, setClearKeys] = useState<Set<string>>(new Set());
  const [resetKeys, setResetKeys] = useState<Set<string>>(new Set());
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(() => {
    setLoadFailed(false);
    adminConfigApi
      .get()
      .then(setConfig)
      .catch(() => setLoadFailed(true));
  }, []);

  useEffect(load, [load]);

  const fieldByKey = useMemo(() => {
    const map = new Map<string, ConfigField>();
    config?.groups.forEach((group) => group.fields.forEach((field) => map.set(field.key, field)));
    return map;
  }, [config]);

  const pendingCount = Object.keys(draft).length + clearKeys.size + resetKeys.size;

  const setValue = (field: ConfigField, value: DraftValue) => {
    setNotice(null);
    setDraft((prev) => {
      const next = { ...prev };
      // Typing the stored value back is "no change", not a pending edit.
      if (field.kind !== "secret" && sameValue(value, field.value)) delete next[field.key];
      else next[field.key] = value;
      return next;
    });
    setResetKeys((prev) => withoutKey(prev, field.key));
  };

  const toggleKey = (setter: typeof setClearKeys, key: string) => {
    setNotice(null);
    setter((prev) => {
      const next = new Set(prev);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };

  const applyPreset = (preset: EmbeddingPreset) => {
    setNotice(null);
    setDraft((prev) => {
      const next = { ...prev };
      for (const [key, value] of Object.entries(preset.values)) {
        const field = fieldByKey.get(key);
        if (field && sameValue(value, field.value)) delete next[key];
        else next[key] = value;
      }
      return next;
    });
  };

  const discard = () => {
    setDraft({});
    setClearKeys(new Set());
    setResetKeys(new Set());
    setError(null);
  };

  const save = async () => {
    setSaving(true);
    setError(null);
    setNotice(null);
    try {
      const result = await adminConfigApi.update({
        values: draft,
        clear: [...clearKeys],
        reset: [...resetKeys],
      });
      setConfig(result.config);
      setDraft({});
      setClearKeys(new Set());
      setResetKeys(new Set());
      setNotice(
        result.changed.length === 0
          ? "Không có thay đổi nào cần lưu."
          : `Đã lưu và áp dụng ${result.changed.length} cấu hình. Không cần khởi động lại.`,
      );
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Không lưu được cấu hình.");
    } finally {
      setSaving(false);
    }
  };

  if (loadFailed) {
    return (
      <div className="page admin-dashboard-page business-dashboard admin-workspace">
        <AdminPageHeader eyebrow="Platform configuration" title="Cấu hình hệ thống" description="Khóa API và thông số vận hành." />
        <div className="alert alert-danger">
          Không tải được cấu hình từ backend.{" "}
          <button className="cfg-link" type="button" onClick={load}>
            Thử lại
          </button>
        </div>
      </div>
    );
  }

  if (!config) {
    return (
      <div className="page admin-dashboard-page business-dashboard admin-workspace">
        <div className="skeleton" style={{ height: 260 }} />
      </div>
    );
  }

  const group = config.groups.find((item) => item.id === activeId) ?? config.groups[0];
  const changingEmbedding = EMBEDDING_IDENTITY_KEYS.some((key) => key in draft);

  return (
    <div className="page admin-dashboard-page business-dashboard admin-workspace cfg-page">
      <AdminPageHeader
        eyebrow="Platform configuration"
        title="Cấu hình hệ thống"
        description="Dán khóa API và chỉnh thông số vận hành. Thay đổi được lưu vào cơ sở dữ liệu, áp dụng ngay và giữ nguyên sau khi khởi động lại; giá trị đã lưu được ưu tiên hơn biến môi trường."
      />

      <div className="admin-segmented cfg-tabs" role="tablist" aria-label="Nhóm cấu hình">
        {config.groups.map((item) => {
          const dirty = item.fields.some(
            (field) => field.key in draft || clearKeys.has(field.key) || resetKeys.has(field.key),
          );
          return (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={item.id === group.id}
              className={item.id === group.id ? "is-active" : ""}
              onClick={() => setActiveId(item.id)}
            >
              {item.title}
              {dirty ? <i className="cfg-dirty-dot" aria-label="có thay đổi chưa lưu" /> : null}
            </button>
          );
        })}
      </div>

      {notice ? (
        <div className="alert alert-success" role="status">
          <CheckIcon size={15} /> {notice}
        </div>
      ) : null}
      {error ? (
        <div className="alert alert-danger" role="alert">
          <AlertIcon size={15} /> {error}
        </div>
      ) : null}

      <section className="business-panel cfg-panel">
        <div className="business-panel-head">
          <div>
            <h3>{group.title}</h3>
            <p>{group.description}</p>
          </div>
        </div>

        {group.id === "embedding" ? (
          <EmbeddingHelper presets={EMBEDDING_PRESETS} onApply={applyPreset} changing={changingEmbedding} />
        ) : null}

        <div className="cfg-grid">
          {group.fields.map((field) => (
            <FieldRow
              key={field.key}
              field={field}
              draft={draft}
              clearing={clearKeys.has(field.key)}
              resetting={resetKeys.has(field.key)}
              onChange={(value) => setValue(field, value)}
              onToggleClear={() => toggleKey(setClearKeys, field.key)}
              onToggleReset={() => toggleKey(setResetKeys, field.key)}
              group={group}
            />
          ))}
        </div>
      </section>

      <div className="cfg-savebar" aria-live="polite">
        <span>{pendingCount === 0 ? "Chưa có thay đổi" : `${pendingCount} thay đổi chưa lưu`}</span>
        <button className="btn btn-outline btn-sm" type="button" onClick={discard} disabled={pendingCount === 0 || saving}>
          Hủy thay đổi
        </button>
        <button className="btn btn-primary btn-sm" type="button" onClick={() => void save()} disabled={pendingCount === 0 || saving}>
          {saving ? <LoaderIcon size={14} className="icon-spin" /> : <CheckIcon size={14} />}
          Lưu và áp dụng
        </button>
      </div>
    </div>
  );
}

function withoutKey(set: Set<string>, key: string): Set<string> {
  if (!set.has(key)) return set;
  const next = new Set(set);
  next.delete(key);
  return next;
}

function EmbeddingHelper({
  presets,
  onApply,
  changing,
}: {
  presets: EmbeddingPreset[];
  onApply: (preset: EmbeddingPreset) => void;
  changing: boolean;
}) {
  return (
    <div className="cfg-presets">
      <strong>Mẫu cấu hình nhanh</strong>
      <div className="cfg-preset-row">
        {presets.map((preset) => (
          <button key={preset.label} type="button" className="btn btn-outline btn-sm" title={preset.hint} onClick={() => onApply(preset)}>
            {preset.label}
          </button>
        ))}
      </div>
      {changing ? (
        <div className="alert alert-warning">
          Đổi embedding làm vector cũ không dùng được. Giữ tên collection mới đi kèm mẫu, lưu, rồi nạp lại tài liệu:{" "}
          <code>docker compose exec backend python scripts/ingest_sample_documents.py</code>
        </div>
      ) : null}
    </div>
  );
}

function FieldRow({
  field,
  draft,
  clearing,
  resetting,
  onChange,
  onToggleClear,
  onToggleReset,
  group,
}: {
  field: ConfigField;
  draft: Record<string, DraftValue>;
  clearing: boolean;
  resetting: boolean;
  onChange: (value: DraftValue) => void;
  onToggleClear: () => void;
  onToggleReset: () => void;
  group: ConfigGroup;
}) {
  const id = `cfg-${field.key}`;
  const edited = field.key in draft;
  const current = edited ? draft[field.key] : (field.value as DraftValue);
  const secret = isSecretValue(field.value) ? field.value : null;

  let control: React.ReactNode;
  if (field.kind === "bool") {
    control = (
      <label className="cfg-check">
        <input id={id} type="checkbox" checked={Boolean(current)} onChange={(event) => onChange(event.target.checked)} />
        <span>{current ? "Đang bật" : "Đang tắt"}</span>
      </label>
    );
  } else if (field.kind === "select") {
    control = (
      <select id={id} value={String(current)} onChange={(event) => onChange(event.target.value)}>
        {field.options.map((option) => (
          <option key={option} value={option}>
            {option}
          </option>
        ))}
      </select>
    );
  } else if (field.kind === "secret") {
    control = (
      <div className="cfg-secret">
        <input
          id={id}
          type="password"
          autoComplete="new-password"
          spellCheck={false}
          disabled={clearing}
          value={edited ? String(draft[field.key]) : ""}
          placeholder={
            clearing
              ? "Sẽ xóa khi lưu"
              : secret?.is_set
                ? `Đã đặt (${secret.preview}) - nhập khóa mới để thay`
                : field.placeholder || "Chưa đặt"
          }
          onChange={(event) => onChange(event.target.value)}
        />
        {secret?.is_set || clearing ? (
          <button className="btn btn-ghost btn-sm" type="button" onClick={onToggleClear}>
            {clearing ? "Hoàn tác" : "Xóa khóa"}
          </button>
        ) : null}
      </div>
    );
  } else if (field.kind === "textarea") {
    control = <textarea id={id} rows={3} value={String(current)} onChange={(event) => onChange(event.target.value)} />;
  } else if (field.kind === "int" || field.kind === "float") {
    control = (
      <input
        id={id}
        type="number"
        min={field.min ?? undefined}
        max={field.max ?? undefined}
        step={field.kind === "int" ? 1 : "any"}
        value={String(current)}
        onChange={(event) => onChange(event.target.value === "" ? "" : Number(event.target.value))}
      />
    );
  } else {
    control = <input id={id} type="text" spellCheck={false} value={String(current)} onChange={(event) => onChange(event.target.value)} />;
  }

  const range =
    (field.kind === "int" || field.kind === "float") && (field.min !== null || field.max !== null)
      ? `Khoảng ${field.min ?? "…"} – ${field.max ?? "…"}.`
      : "";

  return (
    <div className={`cfg-field${edited || clearing || resetting ? " is-edited" : ""}`} data-group={group.id}>
      <div className="cfg-label-row">
        <label htmlFor={id}>{field.label}</label>
        {field.impact === "reindex" ? <span className="cfg-chip cfg-chip-warn">Cần nạp lại tài liệu</span> : null}
        {field.source === "db" ? <span className="cfg-chip">Đã tùy chỉnh</span> : null}
      </div>
      {control}
      <p className="cfg-help">
        {[field.help, range].filter(Boolean).join(" ")}
        {field.source === "db" && field.kind !== "secret" ? (
          <>
            {" "}
            <button className="cfg-link" type="button" onClick={onToggleReset}>
              {resetting ? "Hoàn tác" : "Về giá trị môi trường"}
            </button>
          </>
        ) : null}
      </p>
    </div>
  );
}
