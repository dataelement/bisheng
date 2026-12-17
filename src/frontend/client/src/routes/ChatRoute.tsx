import { useEffect } from 'react';
import { useParams } from 'react-router-dom';
import { useToastContext } from '~/Providers';
import ChatView from '~/components/Chat/ChatView';
import { PageLoading } from "~/components/ui/icon/Loading/PageLoading";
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

  const modelsQuery = useGetModelsQuery({
    enabled: isAuthenticated,
    refetchOnMount: 'always',
  });
  const endpointsQuery = useGetEndpointsQuery({ enabled: isAuthenticated });

  if (endpointsQuery.isLoading || modelsQuery.isLoading) {
    return (
      <div className="flex h-full items-center justify-center" aria-live="polite" role="status">
        <PageLoading />
      </div>
    );
  }

  if (!isAuthenticated) {
    return null;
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