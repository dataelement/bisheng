import { useQuery } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { Navigate } from 'react-router-dom';
import request from '~/api/request';
import { useAuthContext } from '~/hooks/AuthContext';

export function useProcurementCenterAccess(enabled = true) {
  const { user } = useAuthContext();
  const query = useQuery({
    queryKey: ['zhgyl-procurement-center-access', user?.id],
    queryFn: async () => {
      const result = await request.get<{ data?: { allowed?: boolean } }>('/api/v1/zhgyl/procurement-center/access', {
        skip403Redirect: true,
        skipMaintenance: true,
        showError: false,
      });
      return result.data?.allowed === true;
    },
    enabled: enabled && user?.id != null,
    retry: false,
    staleTime: 0,
  });
  return {
    loading: user?.id == null || query.isLoading,
    allowed: enabled && user?.id != null && query.isSuccess && query.data === true,
  };
}

export function ProcurementCenterGate({ children }: { children: ReactNode }) {
  const { allowed, loading } = useProcurementCenterAccess();
  if (loading) return null;
  return allowed ? <>{children}</> : <Navigate to="/403" replace />;
}
