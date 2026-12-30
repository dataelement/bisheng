/**
 * One memory, opened from the memory list (F132, AC-88 / AC-107).
 *
 * Shows the memory, metadata and Markdown details in a dialog. AI changes and undo
 * replace the current version without closing the dialog.
 */
import { isApiError } from "@bisheng/api-client";
import { Button, Modal, ModalClose, Skeleton, SkeletonGroup, notification } from "@bisheng/ui";
import { useMutation, useQuery } from "@tanstack/react-query";
import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent, type MouseEvent } from "react";
import TextareaAutosize from "react-textarea-autosize";
import {
  editMemoryItemApi,
  getMemoryItemDetailApi,
  memoryErrorMessage,
  reviseMemoryItemApi,
  type MemoryItem,
  type MemoryItemVersion,
} from "~/api/memory";
import { ComposerSendIcon } from "~/components/Chat/Input/ComposerSendIcon";
import "~/components/Chat/chat-composer.css";
import { memorySourceLabel, memoryTypeLabel } from "~/components/Memory/memoryLabels";
import { useLocalize } from "~/hooks";
import { useLiveAnnouncer } from "~/Providers/AnnouncerContext";
import { useConfirm } from "~/Providers/ConfirmContext";

// Loaded on demand: the markdown stack is heavy and only an opened memory needs it.
const MarkdownLite = lazy(() => import("~/components/Chat/Messages/Content/MarkdownLite"));

export interface MemoryDetailViewProps {
  open: boolean;
  item: MemoryItem;
  onClose: () => void;
  onRestoreFocus: () => void;
  deleting: boolean;
  deleteError: string;
  onDelete: (item: MemoryItem) => void;
  /** The item was replaced by a new version (AI change or its undo): follow the new id. */
  onReplaced: (newItemId: string) => Promise<void>;
}

type Notice = { kind: "revised"; previous: MemoryItemVersion } | { kind: "unchanged" } | null;

export function MemoryDetailView({
  open, item, onClose, onRestoreFocus, deleting, deleteError, onDelete, onReplaced,
}: MemoryDetailViewProps) {
  const localize = useLocalize();
  const { announcePolite } = useLiveAnnouncer();
  const confirm = useConfirm();
  const [instruction, setInstruction] = useState("");
  const [notice, setNotice] = useState<Notice>(null);
  const [error, setError] = useState("");
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const instructionInput = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    if (!open) {
      setConfirmDiscard(false);
      return;
    }
    setInstruction("");
    setNotice(null);
    setError("");
  }, [open]);

  const detailQuery = useQuery({
    queryKey: ["memory", "detail", item.id],
    queryFn: () => getMemoryItemDetailApi(item.id),
    enabled: open && item.has_detail,
  });

  const revise = useMutation({
    mutationFn: (text: string) => reviseMemoryItemApi(item.id, text),
    onSuccess: async (result) => {
      setError("");
      if (!result.changed) {
        setNotice({ kind: "unchanged" });
        return;
      }
      setInstruction("");
      await onReplaced(result.item_id);
      setNotice({ kind: "revised", previous: result.previous });
    },
    onError: (err) => {
      if (isApiError(err) && (err.kind === "canceled" || err.presentation !== "none")) return;
      const message = memoryErrorMessage(err, localize("memory.revise_failed"));
      notification.error(message);
      // Radix hides the notification portal from assistive technology while this dialog is open.
      announcePolite({ message, isStatus: true });
    },
  });

  const undo = useMutation({
    mutationFn: (previous: MemoryItemVersion) =>
      editMemoryItemApi(item.id, {
        content: previous.summary,
        type: previous.type,
        event_time: previous.event_time,
        detail: previous.detail,
      }),
    onSuccess: async (result) => {
      setError("");
      setNotice(null);
      await onReplaced(result.item_id);
    },
    onError: (err) => setError(memoryErrorMessage(err, localize("memory.save_failed"))),
  });

  const submitting = revise.isLoading || undo.isLoading || deleting;
  const handleDelete = async (event: MouseEvent<HTMLButtonElement>) => {
    const trigger = event.currentTarget;
    const confirmed = await confirm({
      variant: "destructive",
      title: localize("memory.delete_confirm_title"),
      description: localize("memory.delete_confirm_desc"),
      trigger,
    });
    if (confirmed && trigger.isConnected) onDelete(item);
  };
  const submit = () => {
    const text = instruction.trim();
    if (!text || submitting) return;
    setNotice(null);
    revise.mutate(text);
  };
  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    // Enter sends, Shift+Enter breaks the line; never while an IME is composing.
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    }
  };

  const detailBody = () => {
    if (!item.has_detail) return <p className="text-body text-text-3">{localize("memory.no_detail")}</p>;
    if (detailQuery.isError) {
      return (
        <div className="flex items-center gap-2 text-body-sm text-text-3">
          {memoryErrorMessage(detailQuery.error, localize("memory.detail_load_failed"))}
          <Button size="small" variant="text" color="default" onClick={() => void detailQuery.refetch()}>
            {localize("memory.retry")}
          </Button>
        </div>
      );
    }
    if (detailQuery.isLoading) {
      return (
        <SkeletonGroup label={localize("memory.loading")} local className="flex flex-col gap-3">
          <Skeleton width="92%" height={14} />
          <Skeleton width="84%" height={14} />
          <Skeleton width="66%" height={14} />
        </SkeletonGroup>
      );
    }
    return (
      // Body text under the heading; markdown lists and paragraphs keep their structure.
      <div className="break-words text-body leading-7 text-text-1 [&_li]:my-1 [&_ol]:list-decimal [&_ol]:pl-5 [&_p:last-child]:mb-0 [&_ul]:list-disc [&_ul]:pl-5">
        <Suspense fallback={<p className="whitespace-pre-wrap">{detailQuery.data ?? ""}</p>}>
          <MarkdownLite content={detailQuery.data ?? ""} />
        </Suspense>
      </div>
    );
  };

  const footer = (
    <div className="w-full">
      {revise.isLoading && (
        <p className="mb-2 text-body-sm text-text-3" role="status">
          {localize("memory.revising")}
        </p>
      )}
      {notice && (
        <div className="mb-2 flex items-center gap-2 text-body-sm text-text-2" role="status">
          {notice.kind === "revised" ? (
            <>
              <span>{localize("memory.revised")}</span>
              <Button
                size="small"
                variant="text"
                color="default"
                loading={undo.isLoading}
                disabled={submitting}
                onClick={() => undo.mutate(notice.previous)}
              >
                {localize("memory.undo")}
              </Button>
            </>
          ) : (
            <span>{localize("memory.revise_unchanged")}</span>
          )}
        </div>
      )}
      {(deleteError || error) && (
        <p role="alert" className="mb-2 text-body-sm text-danger">
          {deleteError || error}
        </p>
      )}
      <div className="memory-composer">
        <div className="dsh-chat-composer flex w-full flex-col items-start overflow-hidden">
          <div className="dsh-composer-writing">
            <TextareaAutosize
              ref={instructionInput}
              aria-label={localize("memory.revise_label")}
              value={instruction}
              onChange={(e) => setInstruction(e.target.value)}
              onKeyDown={handleKeyDown}
              disabled={submitting}
              maxLength={2000}
              placeholder={localize("memory.revise_placeholder")}
              className="dsh-composer-editor block resize-none disabled:text-text-3"
            />
          </div>
          <div className="dsh-composer-toolbar flex w-full min-w-0 items-center justify-end">
            <Button
              type="button"
              shape="circle"
              iconOnly
              className="dsh-composer-submit dsh-composer-send disabled:!bg-fill-3 disabled:!text-text-3 [&_.dsh-composer-web-send-icon]:size-[18px]"
              aria-label={localize("memory.revise_send")}
              title={localize("memory.revise_send")}
              icon={<ComposerSendIcon />}
              loading={revise.isLoading}
              disabled={submitting || !instruction.trim()}
              onClick={submit}
            />
          </div>
        </div>
      </div>
    </div>
  );

  const detail = (
    <Modal
      open={open}
      title={localize("memory.detail_label")}
      closeLabel={localize("memory.close")}
      className="min-[576px]:h-[80dvh] min-[576px]:max-h-[min(600px,calc(100dvh-64px))]"
      submitting={submitting}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      beforeClose={(source) => {
        if (source === "close-button" || !instruction.trim()) return;
        setConfirmDiscard(true);
        return false;
      }}
      onCloseAutoFocus={(event) => {
        event.preventDefault();
        onRestoreFocus();
      }}
      footer={footer}
    >
      <article data-memory-detail={item.id}>
        <div className="flex items-start justify-between gap-3">
          <h3 className="min-w-0 whitespace-pre-wrap break-words text-h3 text-text-1">{item.content}</h3>
          <Button size="small" variant="outlined" color="danger" loading={deleting} disabled={submitting} onClick={handleDelete}>
            {localize("memory.delete")}
          </Button>
        </div>
        <dl className="mt-4 grid grid-cols-[max-content_minmax(0,1fr)] gap-x-6 gap-y-2 text-body-sm">
          <dt className="text-text-3">{localize("memory.field.type")}</dt>
          <dd className="text-text-1">{memoryTypeLabel(item.type, localize)}</dd>
          <dt className="text-text-3">{localize("memory.field.source")}</dt>
          <dd className="break-words text-text-1">{memorySourceLabel(item.source, localize)}</dd>
          <dt className="text-text-3">{localize("memory.updated_at")}</dt>
          <dd className="tabular-nums text-text-1">{item.recorded_at ?? ""}</dd>
        </dl>
        <section className="mt-4 border-t border-border-base pt-4" aria-label={localize("memory.detail_label")}>
          {detailBody()}
        </section>
      </article>
    </Modal>
  );

  return (
    <>
      {detail}
      <Modal
        open={open && confirmDiscard}
        onOpenChange={setConfirmDiscard}
        size="small"
        closable={false}
        title={localize("com_subscription.unsaved_edits_confirm_close")}
        onCloseAutoFocus={(event) => {
          if (open) {
            event.preventDefault();
            instructionInput.current?.focus({ preventScroll: true });
          }
        }}
        footer={
          <>
            <ModalClose asChild>
              <Button color="default" variant="outlined">{localize("memory.cancel")}</Button>
            </ModalClose>
            <Button onClick={() => {
              setConfirmDiscard(false);
              onClose();
            }}>
              {localize("memory.close")}
            </Button>
          </>
        }
      />
    </>
  );
}
