import { useChatHost } from "../components/ChatHost";

/** Under an answer whose run the user stopped: what was written so far stays above it. Not a failure. */
export function RunStoppedNote() {
  const { localize } = useChatHost();
  return (
    <div role="status" data-testid="message-stopped" className="mt-1 flex items-center gap-1.5 text-caption text-text-3">
      <span aria-hidden className="size-1.5 rounded-[1px] bg-current opacity-60" />
      {localize("shared:run_steps.stopped")}
    </div>
  );
}
