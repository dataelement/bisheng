import { Input } from "@bisheng/ui";

interface QuietInputProps {
  id?: string;
  label: string;
  /** Shown as a caption when given an id, otherwise only read out. */
  value: string;
  placeholder: string;
  maxLength: number;
  onChange: (value: string) => void;
}

/** Reads as text until it is pointed at: a page of outlined boxes would hide the values in them. */
export function QuietInput({ id, label, value, placeholder, maxLength, onChange }: QuietInputProps) {
  return (
    <div>
      {id && <label htmlFor={id} className="block px-3 text-caption text-text-3">{label}</label>}
      <div className="rounded-md ring-inset ring-border-deep focus-within:bg-bg-page focus-within:ring-1 hover:bg-fill-2 focus-within:hover:bg-bg-page">
        <Input id={id} borderless aria-label={id ? undefined : label} title={value} placeholder={placeholder} maxLength={maxLength}
          value={value} onChange={(event) => onChange(event.target.value.slice(0, maxLength))} />
      </div>
    </div>
  );
}
