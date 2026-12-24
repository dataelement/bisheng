import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Outlined } from 'bisheng-icons';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, DropdownMenuCheckboxItem } from '~/components/ui';
import { useLocalize } from '~/hooks';
import type { ConversationDataSource } from '~/hooks/useConversationDataSource';
import { Database } from 'lucide-react';
import { ComposerMenuContext, ComposerSubmenu } from './ComposerSubmenu';
import { ComposerToolPicker } from './ComposerToolPicker';
import { ComposerDataSource, DATA_SOURCE_PAGE } from './ComposerDataSource';
import { KnowledgeSpaceDialog } from './KnowledgeSpaceDialog';
import { useComposerMenuAnchor } from './useComposerMenuAnchor';
import type { KnowledgeItem } from './knowledgeTypes';
import { useAgentToolSelection, type AvailableToolGroup } from './AgentToolSelector';

/** Match Harness: one 16px surface fade, only while more rows remain below. */
function ComposerMenuScroll({ children }: { children: ReactNode }) {
  const viewport = useRef<HTMLDivElement>(null);
  const content = useRef<HTMLDivElement>(null);
  const [overflowBelow, setOverflowBelow] = useState(false);
  useLayoutEffect(() => {
    const element = viewport.current;
    const body = content.current;
    if (!element || !body) return;
    const update = () => setOverflowBelow(
      element.scrollHeight - element.clientHeight - element.scrollTop > 1,
    );
    const observer = new ResizeObserver(update);
    observer.observe(element);
    observer.observe(body);
    element.addEventListener('scroll', update, { passive: true });
    update();
    return () => {
      observer.disconnect();
      element.removeEventListener('scroll', update);
    };
  }, []);
  return <div className="dsh-command-scroll-frame" data-overflow-below={overflowBelow || undefined}>
    <div ref={viewport} className="dsh-command-scroll">
      <div ref={content}>{children}</div>
    </div>
  </div>;
}

const EMPTY_TOOLS: AvailableToolGroup[] = [];

interface Props {
  disabled?: boolean;
  availableTools?: AvailableToolGroup[];
  showTools?: boolean;
  showResearch?: boolean;
  researchActive?: boolean;
  onResearchChange?: () => void;
  children?: ReactNode;
  showKnowledgeSelection?: boolean;
  showFileUpload?: boolean;
  fileUploadDisabled?: boolean;
  /** Why uploading is off right now; replaces the upload rows' description while they are disabled. */
  fileUploadDisabledReason?: string;
  value: KnowledgeItem[];
  onChange: (value: KnowledgeItem[]) => void;
  dataSource?: ConversationDataSource | null;
  /** Absent where a data source cannot be used. */
  onDataSourceChange?: (value: ConversationDataSource | null) => void;
  onFileUploadClick?: () => void;
  onFolderUploadClick?: () => void;
  onReturnEditorFocus?: () => void;
}

/** Chat context sources: local files and authorized knowledge spaces. */
export function ChatResourceMenu({ disabled, showKnowledgeSelection, showFileUpload,
  fileUploadDisabled, fileUploadDisabledReason, value, onChange, onFileUploadClick, onFolderUploadClick, onReturnEditorFocus,
  availableTools = EMPTY_TOOLS, showTools,
  showResearch, researchActive, onResearchChange, dataSource = null, onDataSourceChange, children }: Props) {
  const localize = useLocalize();
  const uploadLockReason = fileUploadDisabled ? fileUploadDisabledReason : undefined;
  const toolSelection = useAgentToolSelection();
  const trigger = useRef<HTMLButtonElement>(null);
  const pointerOpened = useRef(false);
  const returnFocus = () => {
    if (pointerOpened.current && onReturnEditorFocus) onReturnEditorFocus();
    else trigger.current?.focus({ preventScroll: true });
  };
  const [open, setOpen] = useState(false);
  const [page, setPage] = useState<string | null>(null);
  const anchor = useComposerMenuAnchor(trigger, open);
  const updateOpen = (next: boolean) => {
    setOpen(next);
    if (!next) setPage(null);
  };
  return <>
    <DropdownMenu open={open} onOpenChange={updateOpen}>
      <DropdownMenuTrigger asChild disabled={disabled}>
        <button ref={trigger} type="button" className="dsh-composer-add" disabled={disabled} data-testid="chat-add-menu"
          title={localize('dshChat.addContext')} aria-label={localize('dshChat.addContext')}
          onPointerDown={() => { pointerOpened.current = true; }}
          onKeyDown={() => { pointerOpened.current = false; }}>
          <svg width="14" height="14" viewBox="0 0 16 16" fill="none" aria-hidden="true" strokeWidth="1.3">
            <path d="M8 2V14M2 8H14" stroke="currentColor" />
          </svg>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="start" alignOffset={anchor.alignOffset}
        collisionPadding={{ top: 12 + anchor.composerTopOffset, right: 12, bottom: 12, left: 12 }}
        style={{ width: anchor.width, '--dsh-composer-menu-top-offset': `${anchor.composerTopOffset}px` } as CSSProperties}
        onEscapeKeyDown={(event) => {
          if (event.isComposing && document.activeElement?.matches('[data-composer-picker-search]')) {
            event.preventDefault();
          }
        }}
        className="dsh-chat-menu dsh-add-menu dsh-command-panel" onCloseAutoFocus={(event) => {
          event.preventDefault();
          returnFocus();
        }}>
        <ComposerMenuScroll>
        <ComposerMenuContext.Provider value={{ page, setPage }}>
        {!page && <>
        {showResearch && <DropdownMenuCheckboxItem data-testid="chat-add-research" aria-label={localize('com_linsight_task_mode')} indicatorSide="right" checked={researchActive}
          disabled={disabled} onCheckedChange={onResearchChange} className="gap-2">
          <Outlined.ListSuccess size={16} /><span className="dsh-command-name">{localize('com_linsight_task_mode')}</span>
          <span className="dsh-command-description">{localize('dshChat.taskDescription')}</span>
        </DropdownMenuCheckboxItem>}
        </>}
        {children}
        {showTools && <ComposerSubmenu label={localize('com_ui_tools')}
          icon={<Outlined.Hammer size={16} />} disabled={disabled}>
          <ComposerToolPicker availableTools={availableTools} selection={toolSelection} disabled={disabled} />
        </ComposerSubmenu>}
        {!page && <>
        {showFileUpload && <DropdownMenuItem data-testid="chat-add-upload-file" aria-label={localize('com_ui_upload_files')} disabled={fileUploadDisabled} onSelect={onFileUploadClick} className="gap-2">
          <Outlined.Attachment size={16} /><span className="dsh-command-name">{localize('com_ui_upload_files')}</span>
          <span className="dsh-command-description">{uploadLockReason || localize('dshChat.uploadDescription')}</span>
        </DropdownMenuItem>}
        {showFileUpload && onFolderUploadClick && <DropdownMenuItem disabled={fileUploadDisabled} onSelect={onFolderUploadClick} className="gap-2">
          <Outlined.FolderClose size={16} /><span className="dsh-command-name">{localize('com_ui_upload_folder')}</span>
          {uploadLockReason && <span className="dsh-command-description">{uploadLockReason}</span>}
        </DropdownMenuItem>}
        </>}
        {showKnowledgeSelection && <ComposerSubmenu
          label={localize('dshChat.selectKnowledge')}
          icon={<Outlined.Book size={16} />}
          description={localize('dshChat.knowledgeDescription')}
          disabled={disabled}>
          <KnowledgeSpaceDialog value={value} onChange={onChange} />
        </ComposerSubmenu>}
        {onDataSourceChange && <ComposerDataSource value={dataSource} onChange={onDataSourceChange} disabled={disabled} />}
        </ComposerMenuContext.Provider>
        </ComposerMenuScroll>
      </DropdownMenuContent>
    </DropdownMenu>
    <div className="dsh-active-capabilities">
      {showResearch && researchActive && <button type="button"
        className="dsh-composer-control dsh-active-capability" aria-pressed="true" disabled={disabled} data-testid="chat-research-active"
        onClick={onResearchChange}>
        <Outlined.ListSuccess size={14} /><span>{localize('com_linsight_task_mode')}</span><Outlined.Close size={12} />
      </button>}
      {dataSource && onDataSourceChange && <span className="inline-flex items-center">
        <button type="button" className="dsh-composer-control dsh-active-capability dsh-capability-main"
          disabled={disabled} data-testid="chat-data-source-active" title={dataSource.name} aria-haspopup="menu"
          aria-label={localize('dshChat.changeDataSource', { name: dataSource.name })}
          onClick={() => { pointerOpened.current = true; setPage(DATA_SOURCE_PAGE); setOpen(true); }}>
          <Database size={14} /><span className="max-w-40 truncate">{dataSource.name}</span>
        </button>
        <button type="button" className="dsh-composer-control dsh-active-capability dsh-capability-remove"
          disabled={disabled} data-testid="chat-data-source-remove"
          title={localize('dshChat.removeDataSource', { name: dataSource.name })}
          aria-label={localize('dshChat.removeDataSource', { name: dataSource.name })} onClick={() => onDataSourceChange(null)}>
          <Outlined.Close size={12} />
        </button>
      </span>}
    </div>
  </>;
}
