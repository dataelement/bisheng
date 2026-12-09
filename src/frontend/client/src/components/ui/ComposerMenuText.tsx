interface ComposerMenuTextProps {
  name: string;
  description?: string;
  showNameTitle?: boolean;
}

/** Shared text layout for composer picker rows. */
export function ComposerMenuText({ name, description, showNameTitle }: ComposerMenuTextProps) {
  return (
    <div className="dsh-command-resource-text min-w-0 flex-1">
      <p className="dsh-command-name text-text-1" title={showNameTitle ? name : undefined}>{name}</p>
      {description && <p className="dsh-command-description">{description}</p>}
    </div>
  );
}
