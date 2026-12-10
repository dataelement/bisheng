import { UserAvatar } from '@bisheng/ui';
import type { ReactNode } from 'react';
import { useLocalize } from '~/hooks';
import cn from '~/utils/cn';
import { KnowledgeSpaceCategoryIcon } from '../../KnowledgeSpaceCategoryIcon';
import { homeTimestamp, type HomeSpace } from './homeSpaces';
import styles from './KnowledgeHomeCard.module.css';

const updatedDateFormatter = new Intl.DateTimeFormat(undefined, {
  year: 'numeric', month: '2-digit', day: '2-digit',
});

interface KnowledgeCardContentProps extends HomeSpace {
  titleId: string;
  creator?: string;
  creatorAvatar?: string;
  headingAction?: ReactNode;
}

export function KnowledgeCardContent({ space, source, titleId, creator, creatorAvatar, headingAction }: KnowledgeCardContentProps) {
  const localize = useLocalize();
  const description = space.description?.trim();
  const timestamp = homeTimestamp(space.updatedAt);
  const updated = timestamp ? new Date(timestamp) : null;
  return <>
    <div className={styles.cardHeading} style={headingAction ? { paddingRight: 0 } : undefined}>
      <KnowledgeSpaceCategoryIcon source={source} className={styles.spaceIcon} size={36} />
      <h2 id={titleId} className={styles.cardTitle} title={space.name}>{space.name}</h2>
      {headingAction}
    </div>
    <p className={cn(styles.description, !description && styles.emptyDescription)} title={description}>
      {description || localize('com_knowledge.home_next.no_description')}
    </p>
    <footer className={`${styles.cardFooter} text-caption`}>
      <span className={styles.owner} title={creator}>
        {(creator || creatorAvatar) && <>
          <UserAvatar className="size-3.5" fallbackClassName="text-caption-sm" name={creator} src={creatorAvatar} alt={creator} />
          <span>{creator}</span>
        </>}
      </span>
      {updated && <time dateTime={updated.toISOString()} className={styles.updated}>
        {localize('com_knowledge.home_next.updated_at', { date: updatedDateFormatter.format(updated) })}
      </time>}
    </footer>
  </>;
}
