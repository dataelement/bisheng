import { Button, Select, Textarea } from '@bisheng/ui';
import { useQuery } from '@tanstack/react-query';
import { useRef, useState, type FormEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { getChatOnlineApi } from '~/api/apps';
import { useLocalize } from '~/hooks';
import { useAuthContext } from '~/hooks/AuthContext';
import { AdvisorIcon } from './AdvisorIcons';
import { PROCUREMENT_PATH } from './procurementPath';
import { businessAdvisors } from './scenes';
import './workspace.css';
import './advisor-chooser.css';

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
      skip403Redirect: true,
      skipMaintenance: true,
      showError: false,
    });
    const matches = list.filter(isOnlineAssistant).filter(app => app.name === name);
    if (matches.length !== 1) return [];
    return [{ scene, id: matches[0].id, exampleIndex }];
  }));
  return apps.flat();
}

export function AdvisorChooser() {
  const t = useLocalize();
  const { user } = useAuthContext();
  const navigate = useNavigate();
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const [question, setQuestion] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const advisors = useQuery({
    queryKey: ['zhgyl-procurement-apps', user?.id],
    queryFn: getAvailableAdvisors,
    enabled: user?.id != null,
    retry: false,
  });
  const loading = advisors.isFetching || user?.id == null;
  const apps = advisors.isSuccess && !loading ? advisors.data : [];
  const selected = apps.length === 1 ? apps[0] : apps.find(app => app.id === selectedId);
  const appPath = (id: string) => `/app/${id}/${ASSISTANT_TYPE}?returnTo=${encodeURIComponent(PROCUREMENT_PATH)}`;

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!selected || !question.trim()) return;
    navigate(appPath(selected.id), { state: { advisorQuestion: question.trim(), advisorScene: selected.scene } });
  }

  return (
    <section className="assistant-home" data-testid="assistant-chooser" aria-busy={loading}>
      <header className="assistant-home-heading">
        <div className="assistant-home-eyebrow"><span aria-hidden="true" />{t('zhgyl.workspace')}</div>
        <h2>{t('zhgyl.title')}</h2>
        {apps.length > 0 && <p>{t('zhgyl.subtitle')}</p>}
        <div className="flight-lights" aria-hidden="true"><i /><i /><i /></div>
      </header>
      {apps.length > 0 ? (
        <>
          <div className="assistant-home-grid">
            {apps.map(({ scene, id, exampleIndex }) => {
              const features = t(`zhgyl.scenes.${scene}.home.features`, { returnObjects: true }) as unknown as string[];
              return (
                <article key={scene} className="assistant-home-card" data-advisor-scene={scene}>
                  <div className="assistant-home-card-top"><span className="assistant-home-icon"><AdvisorIcon scene={scene} /></span></div>
                  <h3>{t(`zhgyl.scenes.${scene}.label`)}</h3>
                  <p>{t(`zhgyl.scenes.${scene}.home.desc`)}</p>
                  <div className="zh-capabilities">{features.map((feature, index) => <div key={feature}><span className="zh-cap-dot">{String(index + 1).padStart(2, '0')}</span><span>{feature}</span></div>)}</div>
                  <button className="zh-home-example" type="button" onClick={() => {
                    setSelectedId(id);
                    setQuestion(t(`zhgyl.scenes.${scene}.examples.${exampleIndex}.text`));
                    inputRef.current?.focus();
                  }}>
                    <small>{t('zhgyl.example')}</small><span>{t(`zhgyl.scenes.${scene}.home.example`)}</span>
                  </button>
                  <Link to={appPath(id)} state={{ advisorScene: scene }} className="zh-home-action" data-testid={`choose-${scene}`}>
                    {t(`zhgyl.scenes.${scene}.home.action`)} →
                  </Link>
                </article>
              );
            })}
          </div>
          <form className="advisor-composer" onSubmit={handleSubmit}>
            <Textarea
              ref={inputRef}
              aria-label={t('zhgyl.advisorEntry.question')}
              placeholder={t('zhgyl.advisorEntry.placeholder')}
              value={question}
              onChange={event => setQuestion(event.target.value)}
              onKeyDown={event => {
                if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing) return;
                event.preventDefault();
                event.currentTarget.form?.requestSubmit();
              }}
              rows={2}
              borderless
              className="w-full"
              textareaClassName="resize-none"
            />
            <div className="advisor-composer-actions">
              {apps.length > 1 ? (
                <Select
                  aria-label={t('zhgyl.advisorEntry.advisor')}
                  placeholder={t('zhgyl.advisorEntry.choose')}
                  options={apps.map(({ scene, id }) => ({ value: id, label: t(`zhgyl.scenes.${scene}.label`) }))}
                  value={selected?.id ?? null}
                  onChange={value => setSelectedId(value == null ? null : String(value))}
                  variant="ghost"
                />
              ) : <span>{t(`zhgyl.scenes.${apps[0].scene}.label`)}</span>}
              <Button type="submit" disabled={!selected || !question.trim()}>{t('shared:app_chat.send')}</Button>
            </div>
          </form>
          <div className="assistant-home-general"><Link to="/c/new">{t('zhgyl.advisorEntry.general')}</Link></div>
        </>
      ) : loading ? (
        <div className="advisor-result" role="status">{t('com_list_loading')}</div>
      ) : advisors.isError ? (
        <div className="advisor-result" role="alert">
          <h3>{t('com_list_load_failed')}</h3>
          <Button type="button" variant="outlined" onClick={() => void advisors.refetch()}>{t('com_ui_retry')}</Button>
        </div>
      ) : (
        <div className="advisor-result">
          <h3>{t('zhgyl.advisorEntry.empty')}</h3>
          <p>{t('zhgyl.advisorEntry.contactAdmin')}</p>
          <Button asChild><Link to="/c/new">{t('zhgyl.advisorEntry.general')}</Link></Button>
        </div>
      )}
    </section>
  );
}
