import { Outlined } from 'bisheng-icons';
import { Trans } from 'react-i18next';
import { Link } from 'react-router-dom';
import { useLocalize } from '~/hooks';
import { cn } from '~/utils';

interface AppCenterIntroProps {
  className?: string;
}

/**
 * The app centre's one line of context: where the list comes from, plus the way
 * to the app square. On a wide layout it sits beside the page title (the module
 * header's description slot); the narrow layout keeps it above the type tabs,
 * because the narrow shell owns the title and there is no header row to sit in.
 */
export function AppCenterIntro({ className }: AppCenterIntroProps) {
  const localize = useLocalize();
  return (
    <p className={cn('flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-1', className)}>
      <span>{localize('com_app.recent_apps_hint')}</span>
      <span>
        <Trans
          i18nKey="com_app.explore_plaza"
          components={{
            cta: (
              <Link
                to="/apps/explore"
                data-testid="apps-explore-link"
                className="inline-flex items-center gap-0.5 font-normal text-blue-500 hover:text-blue-600"
              />
            ),
            arrow: <Outlined.ArrowRight aria-hidden className="size-3.5 shrink-0" />,
          }}
        />
      </span>
    </p>
  );
}