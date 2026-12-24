import { InputList } from '@/components/bs-comp/formFields/InputList';
import { useAssistantStore } from '@/store/assistantStore';
import { Textarea } from '@bisheng/ui';
import { useTranslation } from 'react-i18next';
import { AppHint } from '../../../components/AppHint';

export function OpeningSection() {
    const { t } = useTranslation();
    const { assistantState, dispatchAssistant } = useAssistantStore();
    const opening = assistantState.guide_word ?? '';
    const tooLong = opening.length > 1000;
    return <div className="space-y-4">
        <div>
            <label htmlFor="assistant-opening" className="text-body text-text-2">{t('build.openingStatement')}</label>
            <Textarea id="assistant-opening" className="mt-2" placeholder={t('build.assistantMessageFormat')} value={opening}
                status={tooLong ? 'error' : 'default'} onChange={event => dispatchAssistant('setting', { guide_word: event.target.value })} />
            {tooLong && <p role="alert" className="mt-1 text-caption text-danger">{t('build.maximumPromptLength')}</p>}
        </div>
        <div>
            <p className="flex items-center gap-1 text-body text-text-2">
                {t('build.guidingQuestions')}
                <AppHint content={t('build.recommendQuestionsForUsers')} />
            </p>
            <InputList className="mt-2" rules={[{ maxLength: 50, message: t('build.maxCharacters50') }]}
                value={assistantState.guide_question} placeholder={t('build.enterGuidingQuestions')}
                onChange={list => dispatchAssistant('setting', { guide_question: list as string[] })} />
        </div>
    </div>;
}
