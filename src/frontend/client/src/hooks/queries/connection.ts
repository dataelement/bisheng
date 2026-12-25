import { useQuery } from '@tanstack/react-query';
import { QueryKeys, Time, dataService } from '~/types/chat';
import { logger } from '~/utils';

export const useHealthCheck = () => {
  useQuery([QueryKeys.health], () => dataService.healthCheck(), {
    refetchInterval: Time.TEN_MINUTES,
    retry: false,
    onError: (error) => {
      console.error('Health check failed:', error);
    },
    cacheTime: 0,
    staleTime: 0,
    refetchOnWindowFocus: (query) => {
      if (!query.state.dataUpdatedAt) {
        return true;
      }

      const lastUpdated = new Date(query.state.dataUpdatedAt);
      const tenMinutesAgo = new Date(Date.now() - Time.TEN_MINUTES);

      logger.log(`Last health check: ${lastUpdated.toISOString()}`);
      logger.log(`Ten minutes ago: ${tenMinutesAgo.toISOString()}`);

      return lastUpdated < tenMinutesAgo;
    },
  });
};
