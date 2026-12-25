export {codeNoExecution,code} from './LegacyMarkdownCode';
import React, { memo, useMemo } from 'react';
import { useRecoilValue } from 'recoil';
import { useToastContext } from '~/Providers';

import { useFileDownload } from '~/hooks/queries/data-provider';

import useLocalize from '~/hooks/useLocalize';
import store from '~/store';

type TAnchorProps = {
  href: string;
  children: React.ReactNode;
};

export const a: React.ElementType = memo(({ href, children }: TAnchorProps) => {
  const user = useRecoilValue(store.user);
  const { showToast } = useToastContext();
  const localize = useLocalize();

  const {
    file_id = '',
    filename = '',
    filepath,
  } = useMemo(() => {
    const pattern = new RegExp(`(?:files|outputs)/${user?.id}/([^\\s]+)`);
    const match = href.match(pattern);
    if (match && match[0]) {
      const path = match[0];
      const parts = path.split('/');
      const name = parts.pop();
      const file_id = parts.pop();
      return { file_id, filename: name, filepath: path };
    }
    return { file_id: '', filename: '', filepath: '' };
  }, [user?.id, href]);

  const { refetch: downloadFile } = useFileDownload(user?.id ?? '', file_id);
  const props: { target?: string; onClick?: React.MouseEventHandler } = { target: '_new' };

  // In-page anchor (e.g. a generated table-of-contents `#heading`, or a gfm
  // footnote ref). The default `target="_new"` would spawn a blank tab; instead
  // scroll the matching element into view within the current markdown panel.
  if (href?.startsWith('#')) {
    const handleAnchorClick = (event: React.MouseEvent<HTMLAnchorElement>) => {
      event.preventDefault();
      const raw = href.slice(1);
      // href may arrive percent-encoded or as raw CJK; tolerate malformed `%`.
      let id = raw;
      try {
        id = decodeURIComponent(raw);
      } catch {
        id = raw;
      }
      if (!id) {
        return;
      }
      const scope = event.currentTarget.closest('.bs-mkdown') ?? document;
      const target =
        (scope.querySelector(`[id="${CSS.escape(id)}"]`) as HTMLElement | null) ??
        document.getElementById(id);
      target?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    };
    return (
      <a href={href} onClick={handleAnchorClick}>
        {children}
      </a>
    );
  }

  if (!file_id || !filename) {
    return (
      <a href={href} {...props}>
        {children}
      </a>
    );
  }

  const handleDownload = async (event: React.MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    try {
      const stream = await downloadFile();
      if (stream.data == null || stream.data === '') {
        console.error('Error downloading file: No data found');
        showToast({
          status: 'warning',
          message: localize('com_ui_download_error'),
        });
        return;
      }
      const link = document.createElement('a');
      link.href = stream.data;
      link.setAttribute('download', filename);
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(stream.data);
    } catch (error) {
      console.error('Error downloading file:', error);
    }
  };

  props.onClick = handleDownload;
  props.target = '_blank';

  return (
    <a
      href={filepath.startsWith('files/') ? `/api/${filepath}` : `/api/files/${filepath}`}
      {...props}
    >
      {children}
    </a>
  );
});

type TParagraphProps = {
  children: React.ReactNode;
};

export const p: React.ElementType = memo(({ children }: TParagraphProps) => {
  return <p className="mb-2 whitespace-pre-wrap">{children}</p>;
});
