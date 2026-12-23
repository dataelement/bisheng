import '../styles/index.css';
import { CLIENT_MARKDOWN_DEFAULTS } from './markdownConfig';
import { useMarkdownViewport } from './useMarkdownViewport';
import { useCallback, useMemo, useState, type ReactNode } from 'react';
import ReactMarkdown, { type Components, type ExtraProps } from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import rehypeKatex from 'rehype-katex';
import rehypeSlug from 'rehype-slug';
import remarkDirective from 'remark-directive';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import supersub from 'remark-supersub';
import type { Pluggable, Plugin } from 'unified';
import { preprocessLaTeX } from './latex';
import { langSubset } from './languages';
import { artifactPlugin, rehypeBr, remarkCitationPlugin } from './plugins';
import { transformPrivateCitations } from './citationMarkers';
import { MarkdownServicesContext, useMarkdownServices } from './MarkdownServices';
import { CitationText } from './CitationText';
import { MarkdownCode } from './MarkdownCode';
import { MarkdownImage, MarkdownSourceContext, MarkdownTable } from './MarkdownTable';
import { useCitationDetails } from './useCitationDetails';
import type { ChatCitation, ChatCitationPayload, CitationDocumentPreviewState, CitationReferencesDesktopPayload, MarkdownServices } from './types';

export interface ChatMarkdownProps {
  content: string;
  services: MarkdownServices;
  webContent?: ChatCitationPayload[];
  citations?: ChatCitation[] | null;
  messageId?: string;
  onOpenCitationPanel?: (payload: CitationReferencesDesktopPayload) => void;
  /** Takes a cited document instead of the citation panel or drawer, on every screen width. */
  onOpenSourcePreview?: (preview: CitationDocumentPreviewState) => void;
  /** Host plugins, run after the built-in ones. */
  extraRehypePlugins?: Pluggable[];
  /** Renderers for elements those plugins create. Keep each component identity stable. */
  extraComponents?: Record<string, React.ElementType>;
}
function MarkdownLink({ href = '', children }: { href?: string; children?: ReactNode }) {
  const services = useMarkdownServices();
  const custom = services.renderLink?.(href, children);
  if (custom !== undefined) return <>{custom}</>;
  return <a href={href} target={href.startsWith('#') ? undefined : '_blank'} rel="noopener noreferrer" onClick={event => {
    if (href.startsWith('#')) {
      event.preventDefault(); let id = href.slice(1);
      try { id = decodeURIComponent(id); } catch { /* Keep malformed encoded anchors readable. */ }
      const scope = event.currentTarget.closest('.bs-mkdown') ?? document;
      const target = scope.querySelector(`[id="${CSS.escape(id)}"]`) ?? document.getElementById(id);
      target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      return;
    }
    void services.onLinkClick?.(href, event);
  }}>{children}</a>;
}
function ChatMarkdownContent({ content, webContent, citations, messageId, onOpenCitationPanel, onOpenSourcePreview, extraRehypePlugins = [], extraComponents }: Omit<ChatMarkdownProps, 'services'>) {
  const services = useMarkdownServices();
  const [activeKey, setActiveKey] = useState<string | null>(null);
  const [documentPreview, setDocumentPreview] = useState<CitationDocumentPreviewState | null>(null);
  const { transformedContent, citationMap, tableSource } = useMemo(() => {
    let value = services.latexParsing === false ? content : preprocessLaTeX(content);
    if (!/```mermaid[\s\S]*?```/.test(value)) value = value.replace(/```mermaid[\s\S]*$/, '');
    const result = transformPrivateCitations(value, citations);
    // LaTeX preprocessing edits within lines, so `lineStarts` also addresses the original answer.
    return { ...result, tableSource: { text: content, citations, lineStarts: result.lineStarts } };
  }, [content, services.latexParsing, citations]);
  const { details, forbidden, expired, load } = useCitationDetails(citations, citationMap);
  const handleOpen = useCallback((detail: ChatCitation, itemId?: string, locateChunk = true) => {
    const next = { detail, itemId, locateChunk };
    if (onOpenSourcePreview) onOpenSourcePreview(next);
    else if (!services.isMobileLayout && onOpenCitationPanel) {
      onOpenCitationPanel({ messageId, content, webContent, citations, referenceItems: [], initialDocumentPreview: next });
    } else setDocumentPreview(next);
  }, [citations, content, messageId, onOpenCitationPanel, onOpenSourcePreview, services.isMobileLayout, webContent]);
  const handleClose = useCallback((key: string) => setActiveKey(current => current === key ? null : current), []);
  const remarkPlugins: Pluggable[] = [supersub, remarkGfm, remarkDirective, artifactPlugin, [remarkMath, { singleDollarTextMath: CLIENT_MARKDOWN_DEFAULTS.singleDollarTextMath }], remarkCitationPlugin];
  // These existing client plugins use older unified typings; their runtime contract is unchanged.
  const rehypePlugins: Pluggable[] = [rehypeSlug, rehypeBr, [rehypeKatex as unknown as Plugin, { output: CLIENT_MARKDOWN_DEFAULTS.mathOutput }], [rehypeHighlight as unknown as Plugin, { detect: CLIENT_MARKDOWN_DEFAULTS.highlightDetect, ignoreMissing: CLIENT_MARKDOWN_DEFAULTS.highlightIgnoreMissing, subset: langSubset }], ...extraRehypePlugins];
  let citationSequence = 0;
  const components: Components & Record<string, React.ElementType> = {
    code: MarkdownCode,
    pre: ({ children }) => <>{children}</>,
    a: MarkdownLink,
    img: MarkdownImage,
    table: MarkdownTable,
    p: ({ children }) => <p className="mb-2 whitespace-pre-wrap">{children}</p>,
    artifact: props => <>{services.renderArtifact?.(props)}</>,
    citation: ({ children, node }: { children?: ReactNode } & ExtraProps) => <CitationText scope={String(node?.position?.start.offset ?? citationSequence++)} webContent={webContent} citations={citations} citationMap={citationMap}
      details={details} forbidden={forbidden} expired={expired} load={load} activeKey={activeKey} onActiveKeyChange={setActiveKey}
      onClose={handleClose} onOpen={handleOpen} finePointer={services.finePointer ?? false}>{children}</CitationText>,
    ...extraComponents,
  };
  return <>
    <MarkdownSourceContext.Provider value={tableSource}>
      <ReactMarkdown remarkPlugins={remarkPlugins} rehypePlugins={rehypePlugins} components={components}>{transformedContent}</ReactMarkdown>
    </MarkdownSourceContext.Provider>
    {services.renderDocumentPreview(documentPreview, () => setDocumentPreview(null))}
  </>;
}
/** Source-shipped client Markdown pipeline, supplied only with host services. */
export function ChatMarkdown({ services, ...props }: ChatMarkdownProps) {
  const viewport = useMarkdownViewport();
  const resolved = { ...services, latexParsing: services.latexParsing ?? CLIENT_MARKDOWN_DEFAULTS.latexParsing,
    isMobileLayout: services.isMobileLayout ?? viewport.isMobileLayout, finePointer: services.finePointer ?? viewport.finePointer };
  return <MarkdownServicesContext.Provider value={resolved}><div className="bs-mkdown bisheng-chat-markdown"><ChatMarkdownContent key={JSON.stringify([services.scopeKey,props.messageId])} {...props} /></div></MarkdownServicesContext.Provider>;
}
