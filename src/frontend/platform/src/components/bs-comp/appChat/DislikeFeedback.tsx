import { Outlined } from 'bisheng-icons';
import { useTranslation } from 'react-i18next';
import { DISLIKED, getDislikeComment } from './dislikeComment';

interface DislikeFeedbackProps {
    liked: unknown;
    remark: unknown;
    className?: string;
}

/** Read-only dislike verdict and comment shown under an answer in the audit detail. */
export function DislikeFeedback({ liked, remark, className = '' }: DislikeFeedbackProps) {
    const { t } = useTranslation();
    if (liked !== DISLIKED) return null;
    const comment = getDislikeComment(liked, remark);
    return <div role="note" aria-label={t('log.userDisliked')} className={`mt-2 w-fit max-w-full rounded-md bg-fill-1 px-3 py-2 text-body ${className}`}>
        <div className="flex items-center gap-1.5 text-text-2">
            <Outlined.ThumbsDown size={16} aria-hidden className="shrink-0 text-primary" />
            <span>{t('log.userDisliked')}</span>
            {!comment && <span className="text-text-3">{t('log.noDislikeComment')}</span>}
        </div>
        {comment && <p className="mt-1 whitespace-pre-wrap text-text-1 [overflow-wrap:anywhere]">{comment}</p>}
    </div>;
}
