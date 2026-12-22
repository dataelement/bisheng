import { resolveDshDownloads, startDshDownload } from '@bisheng/api-client';
import { Button, Modal } from '@bisheng/ui';
import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { getDshBrowserConfig } from '@/controllers/API/dshSettings';

interface DownloadButtonProps {
  loggedIn: boolean;
  onLogin: () => void;
}

export function DownloadButton({ loggedIn, onLogin }: DownloadButtonProps) {
  const { t } = useTranslation();

  const [options, setOptions] = useState<Awaited<ReturnType<typeof resolveDshDownloads>>>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function handleDownload(choice?: string) {
    setBusy(true);
    setError('');
    setOptions([]);
    try {
      const config = await getDshBrowserConfig();
      if (!config.enabled || !config.management_enabled) return setError(t('desktopDownload.unavailable'));
      if (config.update_source == null && !choice && config.download_url) {
        window.open(config.download_url, '_blank', 'noopener,noreferrer');
        return;
      }
      if (config.update_source === 'local' && !loggedIn) return onLogin();
      const next = await resolveDshDownloads(config);
      if (!next.length) return setError(t('desktopDownload.missing'));
      const selected = next.find((item) => (choice ? item.url === choice : item.automatic));
      if (selected) startDshDownload(selected.url, import.meta.env.BASE_URL);
      else setOptions(next);
    } catch {
      setError(t('desktopDownload.unavailable'));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button variant="outlined" color="default" loading={busy} onClick={() => handleDownload()}>
        {t('dsh.download')}
      </Button>
      {error && <p role="alert">{error}</p>}
      <Modal
        open={options.length > 0}
        onOpenChange={(v) => {
          if (!v) setOptions([]);
        }}
        size="small"
        title={t('desktopDownload.choose')}
        closeLabel={t('desktopDownload.close')}
        footer={null}
      >
        <div className="flex flex-wrap gap-2">
          {options.map((item) => (
            <Button key={item.url} variant="outlined" color="default" onClick={() => handleDownload(item.url)}>
              {item.label}
            </Button>
          ))}
        </div>
      </Modal>
    </>
  );
}
