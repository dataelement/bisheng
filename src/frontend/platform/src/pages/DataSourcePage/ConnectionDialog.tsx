import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import {
  createDataSourceApi,
  getDataSourceTypesApi,
  testDataSourceApi,
  updateDataSourceApi,
  type ConnectionCheck,
  type DataSource,
  type DataSourceForm,
  type DbType,
} from "@/controllers/API/dataSource";
import { Button, Input, InputNumber, Modal, PasswordInput, Select, Textarea, toast } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { Outlined } from "bisheng-icons";
import { useId, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { DB_TYPE_NAMES, DEFAULT_PORTS, HAS_SCHEMA, connectionReason, showDataSourceError } from "./shared";

interface ConnectionDialogProps {
  source?: DataSource;
  onClose: () => void;
  onSaved: (source: DataSource) => void;
}

const initial = (source?: DataSource): DataSourceForm => ({
  name: source?.name ?? "",
  description: source?.description ?? "",
  db_type: source?.db_type ?? "mysql",
  host: source?.host ?? "",
  port: source?.port ?? DEFAULT_PORTS.mysql,
  database_name: source?.database_name ?? "",
  schema_name: source?.schema_name ?? "",
  username: source?.username ?? "",
  password: null,
  timeout_seconds: source?.timeout_seconds ?? 30,
  max_rows: source?.max_rows ?? 1000,
});

export function ConnectionDialog({ source, onClose, onSaved }: ConnectionDialogProps) {
  const { t } = useTranslation("dataSource");
  const id = useId();
  const labels = useSelectLabels();
  const [form, setForm] = useState(() => initial(source));
  const [pending, setPending] = useState<"test" | "save" | null>(null);
  const [check, setCheck] = useState<ConnectionCheck | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [showLimits, setShowLimits] = useState(false);
  const { data: types = [] } = useQuery(["data-source-types"], getDataSourceTypesApi);

  const before = initial(source);
  // The stored password only goes to the address it was entered for (AC-06).
  const moved = (["host", "port", "database_name", "username"] as const).some((key) => form[key] !== before[key]);
  const needsPassword = !source || moved;
  const complete =
    [form.name, form.host, form.database_name, form.username].every((value) => value.trim()) &&
    form.port > 0 &&
    (!needsPassword || !!form.password);

  const set = <K extends keyof DataSourceForm>(key: K, value: DataSourceForm[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
    setCheck(null);
    setFailure(null);
  };
  const handleType = (value: DbType) => {
    setForm((current) => ({
      ...current,
      db_type: value,
      port: current.port === DEFAULT_PORTS[current.db_type] ? DEFAULT_PORTS[value] : current.port,
      schema_name: HAS_SCHEMA[value] ? current.schema_name : "",
    }));
    setCheck(null);
    setFailure(null);
  };
  const run = async (kind: "test" | "save") => {
    setPending(kind);
    setFailure(null);
    try {
      const result = await testDataSourceApi(form, source?.id);
      setCheck(result);
      if (kind === "test") return;
      const saved = source ? await updateDataSourceApi(source.id, form) : await createDataSourceApi(form);
      if (result.can_write === false) toast.show({ type: "success", message: t("saved") });
      else toast.show({ type: "warning", message: t(result.can_write ? "savedWritable" : "savedUnknownRights") });
      onSaved(saved);
    } catch (error) {
      setCheck(null);
      // What has to be fixed is in this form, so the reason stays next to it.
      const reason = connectionReason(error);
      if (reason) setFailure(t(`connectReason.${reason}`));
      else showDataSourceError(error, t);
    } finally {
      setPending(null);
    }
  };

  const field = (key: string, control: ReactNode, required = true, hint?: string) => (
    <div className="space-y-1.5">
      <label htmlFor={`${id}-${key}`} className="text-sm">
        {t(`form.${key}`)}
        {required && <span className="ml-1 text-destructive">*</span>}
      </label>
      {control}
      {hint && <p className="text-xs text-text-3">{hint}</p>}
    </div>
  );
  const text = (key: "name" | "host" | "database_name" | "schema_name" | "username", maxLength = 255) => (
    <Input
      id={`${id}-${key}`}
      value={form[key]}
      maxLength={maxLength}
      autoComplete="off"
      onChange={(event) => set(key, event.target.value)}
    />
  );

  return (
    <Modal
      open
      onOpenChange={(open) => !open && onClose()}
      maskClosable={false}
      submitting={pending !== null}
      closeLabel={t("cancel")}
      title={t(source ? "editConnection" : "create")}
      footer={
        <>
          <Button variant="outlined" color="default" loading={pending === "test"}
            disabled={!complete || pending !== null} onClick={() => void run("test")}>
            {t("testConnection")}
          </Button>
          <p role="status" className={`mr-auto min-w-0 flex-1 text-left text-body-sm ${failure ? "text-danger" : check?.can_write === false ? "text-success" : "text-warning"}`}>
            {failure ?? (check && t(check.can_write === false ? "testOk" : check.can_write ? "testWritable" : "testUnknownRights"))}
          </p>
          <Button variant="outlined" color="default" disabled={pending !== null} onClick={onClose}>
            {t("cancel")}
          </Button>
          <Button loading={pending === "save"} disabled={!complete || pending !== null} onClick={() => void run("save")}>
            {t("save")}
          </Button>
        </>
      }
    >
      <form className="space-y-4 py-1" onSubmit={(event) => event.preventDefault()}>
        <h3 className="font-medium">{t("form.basics")}</h3>
        {field("name", text("name", 100))}
        {field(
          "description",
          <Textarea id={`${id}-description`} rows={2} maxLength={1000} value={form.description}
            onChange={(event) => set("description", event.target.value)} />,
          false,
        )}
        <h3 className="border-t border-border-base pt-4 font-medium">{t("form.connection")}</h3>
        {field(
          "db_type",
          <Select {...labels} id={`${id}-db_type`} disabled={!!source} value={form.db_type}
            options={(source ? [source.db_type] : types).map((value) => ({ value, label: DB_TYPE_NAMES[value] }))}
            onChange={(value) => value && handleType(value as DbType)} />,
        )}
        <div className="grid grid-cols-[1fr_120px] gap-3">
          {field("host", text("host"))}
          {field(
            "port",
            <InputNumber id={`${id}-port`} min={1} max={65535} precision={0} value={form.port}
              onChange={(value) => set("port", Number(value ?? 0))} />,
          )}
        </div>
        {field(form.db_type === "dm" ? "dm_schema" : form.db_type === "oracle" ? "service_name" : "database_name", text("database_name"))}
        {HAS_SCHEMA[form.db_type] && field("schema_name", text("schema_name"), false, t("form.schemaHint"))}
        <div className="grid grid-cols-2 gap-3">
          {field("username", text("username"))}
          {field(
            "password",
            <PasswordInput id={`${id}-password`} autoComplete="new-password" value={form.password ?? ""}
              onChange={(event) => set("password", event.target.value || null)} />,
            needsPassword,
            source ? t(moved ? "form.passwordAgain" : "form.passwordKeep") : undefined,
          )}
        </div>
        <button type="button" aria-expanded={showLimits} className="flex w-full items-center gap-2 border-t border-border-base pt-4 text-left"
          onClick={() => setShowLimits(!showLimits)}>
          <span className="font-medium">{t("form.limits")}</span>
          {!showLimits && <span className="text-body-sm text-text-3">{t("form.limitsNow", { seconds: form.timeout_seconds, rows: form.max_rows })}</span>}
          <Outlined.Down size={16} aria-hidden className={`ml-auto text-text-3 ${showLimits ? "rotate-180" : ""}`} />
        </button>
        {showLimits && <div className="grid grid-cols-2 gap-3">
          {field(
            "timeout_seconds",
            <InputNumber id={`${id}-timeout_seconds`} min={1} max={300} precision={0} value={form.timeout_seconds}
              onChange={(value) => set("timeout_seconds", Number(value ?? 30))} />,
          )}
          {field(
            "max_rows",
            <InputNumber id={`${id}-max_rows`} min={1} max={10000} precision={0} value={form.max_rows}
              onChange={(value) => set("max_rows", Number(value ?? 1000))} />,
          )}
        </div>}
      </form>
    </Modal>
  );
}
