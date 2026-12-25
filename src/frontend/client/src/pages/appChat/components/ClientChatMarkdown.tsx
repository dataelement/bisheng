import { getCitationAccessScope } from '~/api/citationScope';
import { splitMessageContent } from '@bisheng/chat/core';
import { ChatMarkdown, type ChatMarkdownProps, type MarkdownServices } from '@bisheng/chat';
import { useLaTeXParsing } from '~/store/settings';
import { type ComponentProps } from 'react';
import { getCitationDetail, getCitationUnresolvedReason, resolveCitationDetails } from '~/api/chatApi';
import { getFileDownload } from '~/api/chat/data-service';
import { ArtifactProvider, useToastContext } from '~/Providers';
import { Artifact } from '~/components/Artifacts/Artifact';
import CitationDocumentPreviewDrawer from '~/components/Chat/Messages/Content/CitationDocumentPreviewDrawer';
import { CitationSourceIcon } from '~/components/Chat/Messages/Content/CitationSourceIcon';
import { loadScript } from '~/components/Chat/Messages/Content/Mermaid';
import { useAuthContext, useLocalize } from '~/hooks';
import { copyText } from '~/utils';

type ClientChatMarkdownProps = Omit<ChatMarkdownProps, 'services'> & Pick<MarkdownServices, 'renderLink' | 'renderImage'>;
/** Only client permissions, previews and writes live here; Markdown belongs to chat. */
export function ClientChatMarkdown({ renderLink, renderImage, ...props }: ClientChatMarkdownProps) {
    const localize = useLocalize();
    const latexParsing = useLaTeXParsing();
    const parsed = splitMessageContent(props.content);
    const { user } = useAuthContext();
    const { showToast } = useToastContext();
    return <ArtifactProvider><ChatMarkdown {...props} content={parsed.referenceText} webContent={props.webContent ?? parsed.webContent} services={{
        localize, latexParsing, renderLink, renderImage, scopeKey:getCitationAccessScope(),
        getCitationDetail, resolveCitationDetails, getCitationUnresolvedReason, SourceIcon: CitationSourceIcon,
        copyText,
        renderDocumentPreview: (preview, onClose) => <CitationDocumentPreviewDrawer preview={preview} onClose={onClose} />,
        loadDiagramLibrary: loadScript,
        renderArtifact: values => <Artifact {...values as unknown as ComponentProps<typeof Artifact>} />,
        onLinkClick: async (href, event) => {
            const match = href.match(new RegExp(`(?:files|outputs)/${user?.id}/([^\\s]+)`));
            if (!match) return;
            const parts = match[0].split('/'); const filename = parts.pop(); const id = parts.pop();
            if (!filename || !id || !user?.id) return;
            event.preventDefault();
            try {
                const response = await getFileDownload(user.id, id);
                if (!response.data) { showToast({ status: 'warning', message: localize('com_ui_download_error') }); return; }
                const url = URL.createObjectURL(response.data);
                const link = document.createElement('a'); link.href = url; link.download = filename;
                document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
            } catch { /* The authenticated request interceptor reports download errors. */ }
        },
    }} /></ArtifactProvider>;
}
