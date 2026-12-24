// @ts-strict-ignore
import { Input, Segmented, Select } from '@bisheng/ui';
import { DataSourceField } from '@/components/bs-comp/dataSource/DataSourceField';
import useFlowStore from '../../flowStore';

import { Label } from "@/components/bs-ui/label";
import { useSelectLabels } from "@/components/bs-comp/formFields/useSelectLabels";
import { Switch } from "@bisheng/ui";
import { useEffect,useState } from "react";
import { useTranslation } from "react-i18next";

export default function SqlConfigItem({ data, onChange, onValidate }) {
    const { t } = useTranslation(['flow', 'dataSource']);
    const flow = useFlowStore((state) => state.flow);
    const selectLabels = useSelectLabels();
    const [values, setValues] = useState(data.value);
    const [errors, setErrors] = useState({});

    const { database_engine, db_address, db_name, db_username, db_password, open } = values;

    // 定义可用的数据库选项
    const DATABASE_OPTIONS = ['MySQL', 'Db2', 'PostgreSQL', 'GaussDB', 'Oracle', 'DM8'];
    const engineKey = database_engine?.toLowerCase();
    const isDm = engineKey === 'dm' || engineKey === 'dm8';
    const selectedEngine = isDm ? 'DM8' : DATABASE_OPTIONS.find(engine => engine.toLowerCase() === engineKey);

    // Saved before data sources existed: it has no mode and stays on its own connection (AC-47).
    const usesSource = values.mode === 'data_source';

    // 初始化时设置默认数据库类型
    useEffect(() => {
        if (!database_engine && !usesSource) {
            handleChange("database_engine", "mysql");
        }
    }, []);

    // 校验方法
    const handleValidate = () => {
        if (!open) return; // 开关关闭时无需校验
        if (usesSource) {
            setErrors({ data_source_id: !values.data_source_id });
            return values.data_source_id ? false : t('dataSource:app.sourceRequired');
        }

        const newErrors = {};
        const errorMessages = [];

        const validations = [
            {
                key: "database_engine",
                value: database_engine,
                requiredMsg: t("dbTypeRequired"),
            },
            {
                key: "db_address",
                value: db_address,
                max: 200,
                requiredMsg: t("dbAddressRequired"), // 数据库地址不可为空
                maxMsg: t("dbAddressTooLong"), // 数据库地址最多 200 字
            },
            {
                key: "db_name",
                value: db_name,
                max: 100,
                requiredMsg: isDm ? t("dmSchemaRequired") : t("dbNameRequired"), // 数据库名称不可为空
                maxMsg: t("dbNameTooLong"), // 数据库名称最多 100 字
            },
            {
                key: "db_username",
                value: db_username,
                max: 100,
                requiredMsg: t("dbUsernameRequired"), // 数据库用户名不可为空
                maxMsg: t("dbUsernameTooLong"), // 数据库用户名最多 100 字
            },
            {
                key: "db_password",
                value: db_password,
                requiredMsg: t("dbPasswordRequired"), // 数据库密码不可为空
            },
        ];

        validations.forEach(({ key, value, max, requiredMsg, maxMsg }) => {
            if (!value) {
                newErrors[key] = true;
                errorMessages.push(requiredMsg);
            } else if (max && value.length > max) {
                newErrors[key] = true;
                errorMessages.push(maxMsg);
            }
        });

        setErrors(newErrors);
        return errorMessages.length > 0 ? errorMessages[0] : false;
    };

    // 提供校验回调
    useEffect(() => {
        onValidate(handleValidate);
        return () => onValidate(() => { });
    }, [values, data.required]);

    const update = (patch) => {
        const newValues = { ...values, ...patch };
        setValues(newValues);
        setErrors((prev) => ({ ...prev, ...Object.fromEntries(Object.keys(patch).map(key => [key, false])) })); // 清除错误状态
        onChange(newValues);
    };
    const handleChange = (key, value) => update({ [key]: value });
    // Both sets of fields stay until the save, so switching back loses nothing (AC-52).
    const handleOpen = (checked) =>
        update({ open: checked, ...(checked && !values.mode ? { mode: db_address ? 'manual' : 'data_source' } : {}) });

    return (
        <div className="node-item mb-4 relative" data-key={data.key}>
            {/* 开关 */}
            <Switch
                className="absolute -top-8 right-2"
                checked={open}
                onCheckedChange={handleOpen}
            />

            {open && (
                <div className="mb-4 space-y-2">
                    <Segmented
                        block
                        className="nodrag"
                        aria-label={t('dataSource:app.connection')}
                        value={usesSource ? 'data_source' : 'manual'}
                        onChange={(mode) => update({ mode })}
                        options={[
                            { value: 'data_source', label: t('dataSource:app.modeSource') },
                            { value: 'manual', label: t('dataSource:app.modeManual') },
                        ]}
                    />
                    {!usesSource && <p className="text-xs text-muted-foreground">{t('dataSource:app.manualHint')}</p>}
                </div>
            )}
            {open && usesSource && (
                <DataSourceField
                    app={{ kind: 'workflow', id: flow?.id, creatorId: flow?.user_id }}
                    invalid={errors.data_source_id}
                    value={values.data_source_id ? {
                        data_source_id: values.data_source_id,
                        data_source_name: values.data_source_name,
                        table_ids: values.table_ids ?? null,
                        identity: values.identity ?? 'user',
                    } : null}
                    onChange={(value) => update(value ?? { data_source_id: '', data_source_name: '', table_ids: null, identity: 'user' })}
                />
            )}

            {/* 配置表单 */}
            {open && !usesSource && (
                <>
                    {/* 数据库类型下拉框 */}
                    <Label className="flex items-center bisheng-label">{t("dbType")}</Label>
                    <Select
                        {...selectLabels}
                        options={DATABASE_OPTIONS.map((engine) => ({
                            value: engine,
                            label: engine === "DM8" ? t("dmEngine") : engine,
                        }))}
                        value={selectedEngine ?? (database_engine || null)}
                        onChange={(value) => handleChange("database_engine", value == null ? "" : String(value))}
                        placeholder={t("selectDbType")}
                        status={errors.database_engine ? "error" : "default"}
                        aria-label={t("dbType")}
                        className="nodrag mt-2 mb-4 w-full"
                    />

                    {/* 数据库地址 */}
                    <Label className="flex items-center bisheng-label">{t("dbAddress")}</Label> {/* 数据库地址 */}
                    <Input value={db_address} type="text" onChange={(e) => handleChange("db_address", e.target.value)} className={`mt-2 nodrag ${errors.db_address ? "border-red-500" : ""}`} />

                    {/* 数据库名称 */}
                    <Label className="flex items-center bisheng-label mt-4">{isDm ? t("dmSchema") : t("dbName")}</Label> {/* 数据库名称 */}
                    <Input value={db_name} type="text" onChange={(e) => handleChange("db_name", e.target.value)} className={`mt-2 nodrag ${errors.db_name ? "border-red-500" : ""}`} />

                    <p className="mt-3 text-xs text-muted-foreground">{t("sqlReadOnlyHint")}</p>
                    {/* 数据库用户名 */}
                    <Label className="flex items-center bisheng-label mt-4">{t("dbUsername")}</Label> {/* 数据库用户名 */}
                    <Input value={db_username} type="text" onChange={(e) => handleChange("db_username", e.target.value)} className={`mt-2 nodrag ${errors.db_username ? "border-red-500" : ""}`} />

                    {/* 数据库密码 */}
                    <Label className="flex items-center bisheng-label mt-4">{t("dbPassword")}</Label> {/* 数据库密码 */}
                    <Input value={db_password} type="password" onChange={(e) => handleChange("db_password", e.target.value)} className={`mt-2 nodrag ${errors.db_password ? "border-red-500" : ""}`} />
                </>
            )}
        </div>
    );
}
