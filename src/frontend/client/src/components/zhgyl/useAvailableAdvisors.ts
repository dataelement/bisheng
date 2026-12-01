import { useQuery } from '@tanstack/react-query';
import { getChatOnlineApi } from '~/api/apps';
import { useAuthContext } from '~/hooks/AuthContext';
import { PROCUREMENT_PATH } from './procurementPath';
import { businessAdvisors } from './scenes';

const ASSISTANT_TYPE = 5;

interface OnlineApp {
  id: string;
  name: string;
  flow_type: number;
}

function isOnlineAssistant(value: unknown): value is OnlineApp {
  if (!value || typeof value !== 'object') return false;
  const app = value as Partial<OnlineApp>;
  return app.flow_type === ASSISTANT_TYPE && typeof app.name === 'string' &&
    typeof app.id === 'string' && /^[a-zA-Z0-9-]+$/.test(app.id);
}

async function getAvailableAdvisors() {
  const apps = await Promise.all(businessAdvisors.map(async ({ scene, name, exampleIndex }) => {
    const { list } = await getChatOnlineApi(null, name, -1, 20, 'use', {
      skip403Redirect: true, skipMaintenance: true, showError: false,
    });
    const matches = list.filter(isOnlineAssistant).filter(app => app.name === name);
    if (matches.length !== 1) return [];
    return [{ scene, id: matches[0].id, exampleIndex }];
  }));
  return apps.flat();
}

export function procurementAdvisorPath(id: string) {
  return `/app/${id}/${ASSISTANT_TYPE}?returnTo=${encodeURIComponent(PROCUREMENT_PATH)}`;
}

export function useAvailableAdvisors(enabled = true) {
  const { user } = useAuthContext();
  return useQuery({
    queryKey: ['zhgyl-procurement-apps', user?.id],
    queryFn: getAvailableAdvisors,
    enabled: enabled && user?.id != null,
    retry: false,
  });
}
