import { useEffect } from 'react';
import { useToastContext } from '~/Providers';
import ChatView from '~/components/Chat/ChatView';
import { useLocalize } from '~/hooks';
import useAuthRedirect from './useAuthRedirect';


export default function ChatRoute() {
  useErrorPrompt();

  const { isAuthenticated } = useAuthRedirect();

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