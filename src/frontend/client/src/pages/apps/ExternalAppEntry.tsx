import { useNavigationState } from '~/layouts/navigation/context';
import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import { resolveExternalApp } from '~/api/apps';
import { useLocalize } from '~/hooks';

export default function ExternalAppEntry() {
  const { id } = useParams();
  const suspended = useNavigationState()?.suspended;
  const localize = useLocalize();
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!id || suspended) return;
    let active = true;
    setFailed(false);
    const policy = document.createElement('meta');
    policy.name = 'referrer';
    policy.content = 'no-referrer';
    document.head.appendChild(policy);
    void resolveExternalApp(id).then((url) => {
      if (!active) return;
      const target = new URL(url);
      if ((target.protocol !== 'http:' && target.protocol !== 'https:') || target.username || target.password) {
        setFailed(true);
        return;
      }
      window.location.replace(target.href);
    }).catch(() => {
      if (active) setFailed(true);
    });
    return () => {
      active = false;
      policy.remove();
    };
  }, [id, suspended]);

  return (
    <div className="grid h-full place-items-center text-body-sm text-text-secondary" role="status">
      {localize(failed || !id ? 'com_app.external_unavailable' : 'com_app.external_opening')}
    </div>
  );
}
