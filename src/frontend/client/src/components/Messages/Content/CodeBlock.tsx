import copy from 'copy-to-clipboard';
import React, { useRef, useState } from 'react';
import type { CodeBarProps } from '~/common';
import { Outlined } from 'bisheng-icons';
import useLocalize from '~/hooks/useLocalize';
import { useScrollRevealRef } from '~/hooks';

type CodeBlockProps = Pick<CodeBarProps, 'lang'> & {
  codeChildren: React.ReactNode;
};

const CodeBar: React.FC<CodeBarProps> = React.memo(
  ({ lang, codeRef }) => {
    const localize = useLocalize();
    const [isCopied, setIsCopied] = useState(false);
    return (
      <div className="relative flex items-center justify-between rounded-tl-md rounded-tr-md border-b border-[#E0E0E0] bg-fill-3 px-4 py-2 font-sans text-xs text-[#57606A]">
        <span className="text-sm font-medium">{lang}</span>
        <div className="flex items-center justify-center gap-4">
          <button
            type="button"
            className="ml-auto flex items-center gap-2"
            onClick={async () => {
              const codeString = codeRef.current?.textContent;
              if (codeString != null) {
                setIsCopied(true);
                copy(codeString.trim(), { format: 'text/plain' });

                setTimeout(() => {
                  setIsCopied(false);
                }, 3000);
              }
            }}
          >
            {isCopied ? (
              <>
                <Outlined.Copied size={14} />
                {localize('com_ui_copied')}
              </>
            ) : (
              <>
                <Outlined.Copy size={14} />
                {localize('com_ui_copy_code')}
              </>
            )}
          </button>
        </div>
      </div>
    );
  },
);

const CodeBlock: React.FC<CodeBlockProps> = ({ lang, codeChildren }) => {
  const codeRef = useRef<HTMLElement>(null);
  const codeScrollRevealRef = useScrollRevealRef<HTMLDivElement>();

  return (
    <div className="w-full rounded-md border border-[#E0E0E0] bg-[#F6F8FA] text-xs text-[#24292e]">
      <CodeBar lang={lang} codeRef={codeRef} />
      <div ref={codeScrollRevealRef} className="overflow-y-auto scrollbar-on-scroll p-4">
        <code ref={codeRef} className={`hljs language-${lang} !whitespace-pre`}>
          {codeChildren}
        </code>
      </div>
    </div>
  );
};

export default CodeBlock;
