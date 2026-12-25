import type { ReactNode } from "react";
import { cn } from "@bisheng/ui";

interface AssistantWelcomeProps {
  name: string;
  logo: ReactNode;
  /** The configured opening message, or the description when there is none. */
  greeting?: string | null;
  /** The host's Markdown, with its links and previews. */
  renderMarkdown: (content: string) => ReactNode;
}

/** Lists, images, headings and several lines read badly when centered. */
function isLongForm(text: string): boolean {
  return text.length > 120 || /\n|!\[|^\s*(?:[-*#>]|\d+\.)\s/.test(text);
}

/** Who the assistant is and what it can do, above the composer of a new conversation. */
export function AssistantWelcome({ name, logo, greeting, renderMarkdown }: AssistantWelcomeProps) {
  const text = greeting?.trim() ?? "";
  return (
    <div className="app-chat-welcome" data-testid="assistant-welcome">
      <div className="dsh-chat-headline">
        {logo}
        <h2 className="dsh-chat-headline-title [overflow-wrap:anywhere]">{name}</h2>
      </div>
      {text && (
        <div className={cn("app-chat-welcome-greeting bs-mkdown message-content", !isLongForm(text) && "text-center")}>
          {renderMarkdown(text)}
        </div>
      )}
    </div>
  );
}
