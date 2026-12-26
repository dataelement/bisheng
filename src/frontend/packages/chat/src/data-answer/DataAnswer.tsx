/**
 * F017: an answer built on `query_data` results. Numbers that equal a result cell are underlined;
 * pointing at one draws a line to the value it came from. Matching is done here from the stored
 * tool output, never claimed by the model.
 */
import { Outlined } from 'bisheng-icons';
import {
  useCallback, useId, useLayoutEffect, useMemo, useRef, useState,
  type FocusEvent, type MouseEvent, type PointerEvent, type ReactNode,
} from 'react';
import type { ChatMarkdownProps } from '../content/ChatMarkdown';
import { useChatHost } from '../components/ChatHost';
import { cn } from '@bisheng/ui';
import { analyzeAnswer } from './analyzeAnswer';
import { DataAnswerContext } from './DataAnswerContext';
import './dataAnswer.css';
import { QueryDetail } from './QueryDetail';
import type { DataCall } from './queryResult';
import { rehypeDataAnswer, RESULT_TAG } from './rehypeDataAnswer';
import { InlineResult, ResultView } from './ResultView';

type MarkdownExtras = Pick<ChatMarkdownProps, 'extraRehypePlugins' | 'extraComponents'>;

interface DataAnswerProps {
  content: string;
  /** `query_data` calls behind this answer. Pass a memoized array. */
  calls: DataCall[];
  /** Marks and drawings appear once the text is complete. */
  streaming?: boolean;
  children: (extras: MarkdownExtras) => ReactNode;
}

interface Pointed { keys: string[]; from: HTMLElement | null }

const NONE: Pointed = { keys: [], from: null };
const COMPONENTS = { [RESULT_TAG]: InlineResult };

function pointedAt(target: EventTarget | null): Pointed {
  const element = target instanceof Element ? target.closest<HTMLElement>('[data-c],[data-k]') : null;
  if (!element) return NONE;
  return element.dataset.c ? { keys: element.dataset.c.split(' '), from: element } : { keys: [element.dataset.k ?? ''], from: null };
}

export function DataAnswer(props: DataAnswerProps) {
  return props.calls.length ? <LinkedAnswer {...props} /> : <>{props.children({})}</>;
}

function LinkedAnswer({ content, calls, streaming = false, children }: DataAnswerProps) {
  const { localize } = useChatHost();
  const detailId = useId();
  const root = useRef<HTMLDivElement>(null);
  const [streamed] = useState(streaming);
  const [pointed, setPointed] = useState<Pointed>(NONE);
  const [pinned, setPinned] = useState<Pointed>(NONE);
  const [open, setOpen] = useState(false);
  const [lead, setLead] = useState<{ d: string; end: [number, number] | null } | null>(null);
  const traceLabel = localize('shared:data_answer.trace', { value: '\u0000' });

  const analysis = useMemo(() => (streaming ? null : analyzeAnswer(content, calls)), [streaming, content, calls]);
  const extras = useMemo<MarkdownExtras>(() => (analysis ? {
    extraRehypePlugins: [[rehypeDataAnswer, {
      ...analysis, label: (value: string) => traceLabel.replace('\u0000', value),
    }]],
    extraComponents: COMPONENTS,
  } : {}), [analysis, traceLabel]);
  // The Markdown keeps its DOM while the pointer moves, so a focused number is not lost.
  const latest = useRef(children);
  latest.current = children;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `children` changes on every parent render
  const body = useMemo(() => latest.current(extras), [extras, content]);

  const current = pointed.keys.length ? pointed : pinned;
  const active = useMemo(() => new Set(current.keys), [current]);
  const state = useMemo(() => ({ drawn: analysis?.drawn ?? [], active, animate: streamed }), [analysis, active, streamed]);

  const draw = useCallback(() => {
    const box = root.current;
    if (!box) return;
    const marks = [...box.querySelectorAll<HTMLElement>('[data-c]')];
    const isHit = (mark: HTMLElement) => (mark.dataset.c ?? '').split(' ').some((key) => active.has(key));
    marks.forEach((mark) => mark.classList.toggle('is-on', isHit(mark)));
    if (!active.size) { setLead(null); return; }
    const from = current.from?.isConnected ? current.from : marks.find(isHit);
    const inResult = [...box.querySelectorAll<HTMLElement>('.data-result [data-k], .data-detail [data-k]')]
      .filter((element) => active.has(element.dataset.k ?? '') && !element.closest('.data-strip'));
    // A table the model wrote is its own target when the result is not drawn again.
    const target = inResult[0] ?? marks.find((mark) => mark !== from && isHit(mark) && mark.closest('td'));
    if (!from || !target) { setLead(null); return; }
    const frame = target.closest<HTMLElement>('.data-table-frame');
    if (frame) {
      const cell = target.getBoundingClientRect();
      const view = frame.getBoundingClientRect();
      if (cell.right > view.right) frame.scrollLeft += cell.right - view.right;
      if (cell.bottom > view.bottom) frame.scrollTop += cell.bottom - view.bottom;
      else if (cell.top < view.top + 36) frame.scrollTop += cell.top - view.top - 36;
    }
    const origin = box.getBoundingClientRect();
    const start = [...from.getClientRects()].pop();
    const element = target.matches('[data-target]') ? target : target.querySelector('[data-target]') ?? target;
    const end = element.getBoundingClientRect();
    if (!start || start.top === end.top) { setLead(null); return; }
    const under = element.matches('[data-under], td, [data-c]');
    const gutter = origin.width - (origin.width < 480 ? 5 : 8);
    const x1 = start.right - origin.left;
    const y1 = start.bottom - origin.top - 0.5;
    const x2 = end.right - origin.left + (under ? 0 : 5);
    const y2 = under ? end.bottom - origin.top - 0.5 : end.top + end.height / 2 - origin.top;
    const bend = y2 > y1 ? 6 : -6;
    if (Math.abs(y2 - y1) < 14) { setLead(null); return; }
    setLead({
      d: `M${x1} ${y1}H${gutter - 6}Q${gutter} ${y1} ${gutter} ${y1 + bend}V${y2 - bend}Q${gutter} ${y2} ${gutter - 6} ${y2}H${x2}`,
      end: under ? null : [x2, y2],
    });
  }, [active, current]);

  useLayoutEffect(() => {
    draw();
    const box = root.current;
    if (!box || !active.size) return;
    const observer = new ResizeObserver(draw);
    observer.observe(box);
    return () => observer.disconnect();
  }, [draw, active, open, body]);

  const point = (event: PointerEvent | FocusEvent) => {
    const next = pointedAt(event.target);
    setPointed((previous) => (previous.keys.join() === next.keys.join() && previous.from === next.from ? previous : next));
  };
  const click = (event: MouseEvent) => {
    if ((event.target as Element).closest('.data-source, .data-series-name')) return;
    const next = pointedAt(event.target);
    setPinned(next);
    if (next.from) setOpen(true);
  };

  const sources = [...new Set(analysis?.evidence.map(({ query }) => query.sourceName).filter(Boolean))].join(localize('shared:data_answer.separator'));
  const cut = analysis?.evidence.find(({ query }) => query.truncated);

  return (
    <DataAnswerContext.Provider value={state}>
      <div ref={root} data-testid="data-answer" className={cn('data-answer', analysis && 'is-linked')}
        onPointerOver={(event) => { if (event.pointerType !== 'touch') point(event); }}
        onPointerLeave={() => setPointed(NONE)}
        onFocus={(event) => { if ((event.target as Element).matches('.data-number:focus-visible')) point(event); }}
        onBlur={() => setPointed(NONE)}
        onKeyDown={(event) => { if (event.key === 'Escape') { setPinned(NONE); setPointed(NONE); } }}
        onClick={click}>
        {body}
        {analysis?.below.map((index) => <ResultView key={index} index={index} />)}
        {analysis && (
          <div className="data-source">
            {cut && <p className="data-cut">{localize('shared:data_answer.incomplete', { count: cut.query.rows.length })}</p>}
            <button type="button" className="data-source-toggle" aria-expanded={open} aria-controls={detailId} onClick={() => setOpen(!open)}>
              {sources && <span className="truncate">{localize('shared:data_answer.from', { name: sources })}</span>}
              <span className="data-source-more">{localize('shared:data_answer.viewSql')}</span>
              <Outlined.Down size={16} className={cn('shrink-0 transition-transform duration-200', open && 'rotate-180')} />
            </button>
            <div id={detailId} hidden={!open}>
              {open && analysis.evidence.map((item) => (
                <QueryDetail key={item.index} query={item.query} labels={item.labels} index={item.index} active={active}
                  showRows={!analysis.visible.has(item.index)} />
              ))}
            </div>
          </div>
        )}
        {lead && (
          <svg key={lead.d} className="data-lead" aria-hidden="true">
            <path pathLength={1} d={lead.d} />
            {lead.end && <circle cx={lead.end[0]} cy={lead.end[1]} r={2} />}
          </svg>
        )}
      </div>
    </DataAnswerContext.Provider>
  );
}
