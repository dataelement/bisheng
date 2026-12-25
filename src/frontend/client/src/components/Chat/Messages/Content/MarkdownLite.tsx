// @ts-strict-ignore
import { memo } from 'react';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import supersub from 'remark-supersub';
import ReactMarkdown from 'react-markdown';
import rehypeHighlight from 'rehype-highlight';
import type { PluggableList } from 'unified';
import { codeNoExecution, a, p } from './Markdown';
import { langSubset } from '~/utils';
import { rehypeBr } from '~/utils/rehypeBr';

const MarkdownLite = memo(
  ({ content = '' }: { content?: string }) => {
    const rehypePlugins: PluggableList = [
      // Turn literal <br> into real line breaks (e.g. inside table cells).
      rehypeBr,
      [rehypeKatex, { output: 'mathml' }],
      [
        rehypeHighlight,
        {
          detect: true,
          ignoreMissing: true,
          subset: langSubset,
        },
      ],
    ];

    return (
      <ReactMarkdown
        remarkPlugins={[
          /** @ts-ignore */
          supersub,
          remarkGfm,
          [remarkMath, { singleDollarTextMath: true }],
        ]}
        /** @ts-ignore */
        rehypePlugins={rehypePlugins}
        // linkTarget="_new"
        components={
          {
            code: codeNoExecution,
            a,
            p,
          } as {
            [nodeType: string]: React.ElementType;
          }
        }
      >
        {content}
      </ReactMarkdown>
    );
  },
);

export default MarkdownLite;
