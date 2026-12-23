import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { userContext } from "@/contexts/userContext";
import { getMyDataTablesApi, getSelectableDataSourcesApi } from "@/controllers/API/dataSource";
import { getGuestLinkApi, type GuestLinkKind } from "@/controllers/API/guestLink";
import { Radio, RadioGroup, Select } from "@bisheng/ui";
import { useQuery } from "@tanstack/react-query";
import { useContext, type ReactNode } from "react";
import { useTranslation } from "react-i18next";

/** What an application stores about the data source it uses. */
export interface DataSourceBinding {
  data_source_id: string;
  data_source_name?: string;
  /** null: every table the person can see (AC-64). */
  table_ids: string[] | null;
  identity: "user" | "creator";
}

interface DataSourceFieldProps {
  value: DataSourceBinding | null;
  onChange: (value: DataSourceBinding | null) => void;
  app: { kind: GuestLinkKind; id?: string; creatorId?: number | string | null };
  invalid?: boolean;
}

/** Picks a data source, its tables and whose rights to query with, for an assistant or an agent node. */
export function DataSourceField({ value, onChange, app, invalid }: DataSourceFieldProps) {
  const { t } = useTranslation("dataSource");
  const labels = useSelectLabels();
  const { user } = useContext(userContext);
  const isCreator = app.creatorId != null && String(user?.user_id) === String(app.creatorId);
  const asCreator = value?.identity === "creator";
  const sources = useQuery(["data-sources-selectable"], getSelectableDataSourcesApi);
  const source = sources.data?.find((item) => item.id === value?.data_source_id);
  const usable = !!source;
  const tables = useQuery(["data-source-my-tables", value?.data_source_id], () => getMyDataTablesApi(value!.data_source_id), {
    enabled: usable,
  });
  const guest = useQuery(["guest-link", app.kind, app.id], () => getGuestLinkApi(app.kind, app.id!), {
    enabled: asCreator && !!app.id,
    retry: false,
  });
  const guestOpen = !!guest.data?.enabled && guest.data.system_guest_access;

  const options = (sources.data ?? []).map((item) => ({ value: item.id, label: item.name }));
  // A co-editor sees the name and can keep or remove it, but cannot choose it again (AC-51).
  if (value && !usable) options.unshift({ value: value.data_source_id, label: value.data_source_name || t("app.unknownSource") });
  const names = new Map(tables.data?.map((item) => [item.id, item.label ? `${item.name} (${item.label})` : item.name]));
  const chosen = value?.table_ids ?? [];
  const tableOptions = [
    ...[...names].map(([id, label]) => ({ value: id, label })),
    ...(tables.data ? chosen.filter((id) => !names.has(id)).map((id) => ({ value: id, label: t("app.unknownTable") })) : []),
  ];
  // Someone else may narrow the creator's rights, never point them at more data (AC-42).
  const locked = asCreator && !isCreator;
  const field = (label: string, control: ReactNode) => (
    <div className="space-y-2">
      <p className="bisheng-label">{label}</p>
      {control}
    </div>
  );

  return (
    <div className="nodrag space-y-4 text-sm">
      {field(
        t("app.source"),
        <>
          <Select
            {...labels}
            showSearch
            allowClear
            className="w-full"
            aria-label={t("app.source")}
            placeholder={t("app.choose")}
            loading={sources.isLoading}
            status={invalid ? "error" : undefined}
            emptyText={t("app.noSources")}
            options={options.map((item) => ({ ...item, disabled: locked && item.value !== value?.data_source_id }))}
            value={value?.data_source_id ?? null}
            onClear={() => onChange(null)}
            onChange={(id, option) => {
              if (!id) return onChange(null);
              if (id === value?.data_source_id) return;
              onChange({
                data_source_id: String(id),
                data_source_name: option?.label,
                table_ids: null,
                identity: value?.identity ?? "user",
              });
            }}
          />
          {value && sources.data && !usable && <p className="text-xs text-text-3">{t("app.notUsable")}</p>}
          {source?.description && <p className="line-clamp-2 text-xs text-text-3">{source.description}</p>}
          {sources.data && !options.length && (
            <p className="text-xs text-text-3">
              {t("app.noSourcesHint")}{" "}
              <a className="text-primary hover:underline" href={`${__APP_ENV__.BASE_URL}/filelib?view=source`} target="_blank" rel="noreferrer">{t("app.openSources")}</a>
            </p>
          )}
        </>,
      )}
      {value &&
        field(
          t("app.tables"),
          <>
            <RadioGroup
              value={value.table_ids ? "some" : "all"}
              onValueChange={(next) =>
                onChange({ ...value, table_ids: next === "all" ? null : (tables.data ?? []).map((item) => item.id) })
              }
            >
              <Radio value="all" disabled={locked && !!value.table_ids}>{tables.data ? t("app.allTablesCount", { count: tables.data.length }) : t("app.allTables")}</Radio>
              <Radio value="some" disabled={!value.table_ids && !tables.data?.length}>{t("app.someTables")}</Radio>
            </RadioGroup>
            {value.table_ids && (
              <Select
                {...labels}
                multiple
                showSearch
                className="w-full"
                aria-label={t("app.someTables")}
                loading={tables.isLoading && usable}
                disabled={!tables.data}
                options={tableOptions.map((item) => ({ ...item, disabled: locked && !chosen.includes(item.value) }))}
                value={tables.data ? chosen : []}
                placeholder={t("app.tableCount", { count: chosen.length })}
                // At least one table stays chosen (AC-65).
                onChange={(ids) => ids.length && onChange({ ...value, table_ids: ids.map(String) })}
              />
            )}
          </>,
        )}
      {value &&
        field(
          t("app.identity"),
            <RadioGroup
              direction="vertical"
              value={value.identity}
              onValueChange={(next) => onChange({ ...value, identity: next as DataSourceBinding["identity"] })}
            >
              <Radio value="user" description={t("app.asUserHint")}>{t("app.asUser")}</Radio>
              <Radio
                value="creator"
                disabled={!isCreator && !asCreator}
                description={asCreator ? t(guestOpen ? "app.asCreatorGuestHint" : "app.asCreatorHint") : t(isCreator ? "app.asCreatorHint" : "app.creatorOnly")}
              >
                {t("app.asCreator")}
              </Radio>
            </RadioGroup>,
        )}
    </div>
  );
}
