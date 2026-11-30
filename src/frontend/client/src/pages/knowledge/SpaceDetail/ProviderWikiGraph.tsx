import { useId, useMemo } from 'react';
import type { WikiGraph } from '~/api/knowledgeProviderWiki';
import { useLocalize } from '~/hooks';

const types = ['summary', 'entity', 'concept'];
export const wikiTypeLabel = (type: string) => `com_knowledge.wiki.${types.includes(type) ? type : 'page'}`;

// Page types carry the same colours in the nodes and the legend below the stage.
const tone: Record<string, string> = { summary: '#2f9e6e', entity: '#4a6fd6', concept: '#8264d8' };
const radiusOf = (type: string) => (type === 'summary' ? 27 : 23);
const initials = (title: string) => [...title.trim()][0] ?? '?';
const shorten = (title: string) => ([...title].length > 10 ? `${[...title].slice(0, 10).join('')}…` : title);

interface Props { graph: WikiGraph; selected: string; query?: string; onSelect: (slug: string) => void }

type Positioned = WikiGraph['nodes'][number] & { x: number; y: number; radius: number };

/** Deterministic rings: summary pages sit in the middle, concepts and entities fan outwards.
 *  A radial layout keeps the picture stable between reads (no client-side physics). */
function layoutGraph(graph: WikiGraph) {
  const known = types.filter(type => graph.nodes.some(node => node.page_type === type));
  const rest = [...new Set(graph.nodes.map(node => node.page_type))].filter(type => !types.includes(type));
  const positioned: Positioned[] = [];
  [...known, ...rest].forEach((type, ring) => {
    const group = graph.nodes.filter(node => node.page_type === type);
    const distance = group.length === 1 && ring === 0 ? 0 : 84 + ring * 76;
    group.forEach((node, index) => {
      const angle = -Math.PI / 2 + (index * 2 * Math.PI) / group.length;
      positioned.push({
        ...node,
        radius: radiusOf(node.page_type),
        x: Math.cos(angle) * distance,
        y: Math.sin(angle) * distance * 0.62,
      });
    });
  });
  const extent = Math.max(150, ...positioned.map(node => Math.hypot(node.x, node.y) + node.radius + 58));
  const width = extent * 2;
  return {
    width,
    height: extent * 1.4,
    centerX: extent,
    centerY: extent * 0.7,
    bySlug: new Map(positioned.map(node => [node.slug, node])),
    order: [...known, ...rest],
  };
}

export function ProviderWikiGraph({ graph, selected, query = '', onSelect }: Props) {
  const localize = useLocalize();
  const markerId = `wiki-arrow-${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const layout = useMemo(() => layoutGraph(graph), [graph]);
  const needle = query.trim().toLowerCase();
  const matches = (title: string) => !needle || title.toLowerCase().includes(needle);
  return <div role="group" aria-label={localize('com_knowledge.wiki.graph')}>
    <div className="max-h-[520px] overflow-auto bg-[radial-gradient(circle,#dbe1ec_1px,transparent_1.15px)] [background-size:16px_16px] [background-color:#fafbfe]">
      <svg className="block h-auto w-full min-w-[525px]" style={{ maxHeight: 520 }}
        viewBox={`0 0 ${layout.width} ${layout.height}`}>
        <defs>
          <marker id={markerId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M 0 0 L 10 5 L 0 10 z" fill="#aab4cb" />
          </marker>
        </defs>
        <g transform={`translate(${layout.centerX} ${layout.centerY})`}>
          {graph.edges.map((edge, index) => {
            const a = layout.bySlug.get(edge.source), b = layout.bySlug.get(edge.target);
            if (!a || !b) return null;
            const length = Math.hypot(b.x - a.x, b.y - a.y) || 1;
            const ux = (b.x - a.x) / length, uy = (b.y - a.y) / length;
            const active = selected === edge.source || selected === edge.target;
            const dim = !matches(a.title) && !matches(b.title);
            return <line key={index} x1={a.x + ux * (a.radius + 4)} y1={a.y + uy * (a.radius + 4)}
              x2={b.x - ux * (b.radius + 8)} y2={b.y - uy * (b.radius + 8)}
              stroke={active ? '#3973e5' : '#aab4cb'} strokeWidth={active ? 2 : 1.5}
              markerEnd={`url(#${markerId})`} opacity={dim ? 0.12 : 1} />;
          })}
          {[...layout.bySlug.values()].map(node => {
            const isSelected = selected === node.slug;
            return <g key={node.slug} transform={`translate(${node.x} ${node.y})`} tabIndex={0} role="button"
              aria-label={node.title} aria-pressed={isSelected} opacity={matches(node.title) ? 1 : 0.2}
              className="cursor-pointer outline-none focus-visible:[&>circle:nth-of-type(2)]:stroke-blue-500"
              onClick={() => onSelect(node.slug)}
              onKeyDown={event => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  onSelect(node.slug);
                }
              }}>
              {isSelected && <circle r={node.radius + 7} fill="#d3e2ff" />}
              <circle r={node.radius} fill={tone[node.page_type] ?? '#6b7280'} stroke="#fff" strokeWidth={3} />
              <text y={5} textAnchor="middle" fontSize={15} fontWeight={700} fill="#fff" className="pointer-events-none select-none">
                {initials(node.title)}
              </text>
              <text y={node.radius + 20} textAnchor="middle" fontSize={13} fontWeight={650}
                fill={isSelected ? '#165dff' : '#222b3d'} className="pointer-events-none select-none">
                {shorten(node.title)}
              </text>
            </g>;
          })}
        </g>
      </svg>
    </div>
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-border-base px-3 py-2 text-caption text-text-3">
      {layout.order.map(type => <span key={type} className="inline-flex items-center gap-1.5">
        <i className="inline-block size-2 rounded-full" style={{ background: tone[type] ?? '#6b7280' }} />
        {localize(wikiTypeLabel(type))}
      </span>)}
    </div>
  </div>;
}
