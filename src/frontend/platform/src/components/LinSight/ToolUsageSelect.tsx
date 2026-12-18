import { Select, Tooltip } from '@bisheng/ui';
import { useTranslation } from 'react-i18next';
import { useSelectLabels } from '@/components/bs-comp/formFields/useSelectLabels';
import { cn } from '@/utils';

/** How end users meet one tool group or skill. Stored as two exclusive flags. */
export type ToolUsage = 'optional' | 'default' | 'auto';

interface ToolUsageFlags {
  default_checked?: boolean | number;
  auto_enabled?: boolean | number;
}

export function toolUsageOf(tool: ToolUsageFlags): ToolUsage {
  if (tool.auto_enabled) return 'auto';
  return tool.default_checked ? 'default' : 'optional';
}

/** Tooltip body for the 使用方式 column header: intro, one line per mode, scope note. */
export function ToolUsageHelp({ kind }: { kind: 'tool' | 'skill' }) {
  const { t } = useTranslation('bs');
  return (
    <div className="space-y-2 py-1">
      <p>{t(kind === 'tool' ? 'capabilityUsage.helpIntroTool' : 'capabilityUsage.helpIntroSkill')}</p>
      <dl className="space-y-1">
        {(['optional', 'default', 'auto'] as const).map((usage) => (
          <div key={usage} className="flex gap-2">
            <dt className="shrink-0 font-medium">{t(`capabilityUsage.${usage}`)}</dt>
            <dd>{t(`capabilityUsage.help${usage[0].toUpperCase()}${usage.slice(1)}`)}</dd>
          </div>
        ))}
      </dl>
      <p className="opacity-70">
        {t('capabilityUsage.helpScope')}
        {kind === 'skill' && t('capabilityUsage.helpSkillRecommend')}
      </p>
    </div>
  );
}

interface ToolUsageSelectProps {
  value: ToolUsage;
  toolName: string;
  onChange: (usage: ToolUsage) => void;
  /** Shown but not editable; keeps keyboard focus (used while saving and for read-only rows). */
  readOnly?: boolean;
  disabled?: boolean;
  /** Why the control cannot be changed; shown as a tooltip. */
  reason?: string;
  className?: string;
}

/**
 * Three exclusive options with a one-line explanation each. A Select rather than
 * a segmented control: rows are tight and every option needs a description
 * (Select spec §1).
 */
export function ToolUsageSelect({
  value,
  toolName,
  onChange,
  readOnly = false,
  disabled = false,
  reason,
  className,
}: ToolUsageSelectProps) {
  const { t } = useTranslation('bs');
  const selectLabels = useSelectLabels();
  const options = (['optional', 'default', 'auto'] as const).map((usage) => ({
    value: usage,
    label: t(`capabilityUsage.${usage}`),
    description: t(`capabilityUsage.${usage}Desc`),
  }));

  const control = (
    <Select
      {...selectLabels}
      size="small"
      className={cn('w-[128px]', className)}
      options={options}
      value={value}
      readOnly={readOnly}
      disabled={disabled}
      aria-label={t('capabilityUsage.ariaLabel', { name: toolName })}
      onChange={(next) => {
        if (next && next !== value) onChange(next as ToolUsage);
      }}
    />
  );

  return (
    // Rows open a detail view on click; keep the choice local.
    <div onClick={(event) => event.stopPropagation()}>
      {reason ? (
        <Tooltip content={reason}>
          <span className="inline-flex">{control}</span>
        </Tooltip>
      ) : (
        control
      )}
    </div>
  );
}
