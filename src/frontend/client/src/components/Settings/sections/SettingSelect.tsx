import { Select } from "@bisheng/ui";
import useSelectCopy from "~/hooks/useSelectCopy";

interface SettingSelectProps {
    value: string;
    options: { value: string; label: string; disabled?: boolean }[];
    onValueChange: (value: string) => void;
    disabled?: boolean;
    "aria-label"?: string;
}

/** Select for a settings row; fills the width its row gives it. */
export function SettingSelect({ value, options, onValueChange, disabled, "aria-label": ariaLabel }: SettingSelectProps) {
    const selectCopy = useSelectCopy();
    return (
        <Select
            {...selectCopy}
            options={options}
            value={value}
            onChange={(next) => next != null && onValueChange(String(next))}
            aria-label={ariaLabel}
            disabled={disabled}
            className="w-full"
        />
    );
}
