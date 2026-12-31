import { useLocalize } from '~/hooks';
import { useNavigationState } from './context';

export function AccessBadge({ plugin }: { plugin: string }) {
  const t = useLocalize();
  const pending = useNavigationState()?.pending?.has(plugin);
  return <span className="ml-auto shrink-0 rounded bg-fill-2 px-1.5 py-0.5 text-xs text-text-2">
    {t(pending ? 'com_approval_status_pending' : 'com_workbench_sidebar.apply')}
  </span>;
}
