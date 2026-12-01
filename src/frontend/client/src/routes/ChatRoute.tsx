import { useEffect } from 'react';
import { Navigate, useLocation, useParams } from 'react-router-dom';
import { PROCUREMENT_PATH } from '~/components/zhgyl/procurementPath';
import { ProcurementCenterGate } from '~/components/zhgyl/ProcurementCenterGate';
import { advisorScene } from '~/components/zhgyl/scenes';
import { useToastContext } from '~/Providers';
import ChatView from '~/components/Chat/ChatView';
import { Spinner } from '~/components/svg';
import {
  useGetEndpointsQuery,
  useGetStartupConfig,
  useHealthCheck,
} from '~/hooks/queries/data-provider';
import { useGetModelsQuery } from '~/hooks/queries';
import { useAppStartup, useLocalize } from '~/hooks';
import useAuthRedirect from './useAuthRedirect';


export default function ChatRoute() {
  useErrorPrompt();

  useHealthCheck();
  const { data: startupConfig } = useGetStartupConfig();
  const { isAuthenticated, user } = useAuthRedirect();

  useAppStartup({ startupConfig, user });

  const { conversationId = 'new' } = useParams();
  const { search } = useLocation();

  const modelsQuery = useGetModelsQuery({
    enabled: isAuthenticated,
    refetchOnMount: 'always',
  });
  const endpointsQuery = useGetEndpointsQuery({ enabled: isAuthenticated });

  if (endpointsQuery.isLoading || modelsQuery.isLoading) {
    return (
      <div aria-live="polite" role="status">
        <Spinner className="m-auto text-black dark:text-white" />
      </div>
    );
  }

  if (!isAuthenticated) {
    return null;
  }

  const scene = advisorScene(search);
  const module = new URLSearchParams(search).get('module');
  if (conversationId === 'new' && !module && scene === 'select') {
    return <ProcurementCenterGate><Navigate to={PROCUREMENT_PATH} replace /></ProcurementCenterGate>;
  }

  if (scene || module === 'order-tracking' || module === 'procurement-forecast') {
    return <ProcurementCenterGate><ChatView /></ProcurementCenterGate>;
  }
  return <ChatView />;
}


const useErrorPrompt = () => {
  const search = location.search;
  const params = new URLSearchParams(search);
  const error = params.get('error');
  const { showToast } = useToastContext();
  const localize = useLocalize();

  useEffect(() => {
    if (error) {
      showToast({ message: localize(`api_errors.${error}`, { defaultValue: localize('api_errors.fallback') }), status: 'warning' });
    }
  }, []);
};
