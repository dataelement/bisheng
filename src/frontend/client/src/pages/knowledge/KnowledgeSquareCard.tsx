import { useId } from 'react';
import type { KnowledgeSpace } from '~/api/knowledge';
import { Button } from '~/components/ui/Button';
import { useLocalize } from '~/hooks';
import cn from '~/utils/cn';
import { KnowledgeCardContent } from './home/vnext/KnowledgeCardContent';
import styles from './home/vnext/KnowledgeHomeCard.module.css';
import tokens from './home/vnext/tokens.module.css';

type SquareSpaceStatus = 'join' | 'joined' | 'pending' | 'rejected';

interface KnowledgeSquareCardProps {
  space: KnowledgeSpace;
  status: SquareSpaceStatus;
  onAction?: () => void;
  onPreview?: () => void;
  isActing?: boolean;
}

const actionLabels = {
  join: 'com_knowledge.join',
  joined: 'com_knowledge.joined',
  pending: 'com_knowledge.pending',
  rejected: 'com_knowledge.reapply',
} as const;

export default function KnowledgeSquareCard({ space, status, onAction, onPreview, isActing }: KnowledgeSquareCardProps) {
  const localize = useLocalize();
  const titleId = useId();
  const inactive = status === 'joined' || status === 'pending';

  return (
    <article data-testid="square-kspace-card" className={cn(tokens.scope, styles.card, styles.squareCard)}>
      <button type="button" className={cn(styles.cardLink, 'absolute inset-0')} aria-labelledby={titleId} onClick={onPreview} />
      <div className={cn(styles.cardLink, 'pointer-events-none relative')}>
        <KnowledgeCardContent space={space} source="joined" titleId={titleId}
          creator={space.creator} creatorAvatar={space.creatorAvatar}
          headingAction={
            <Button data-testid="square-kspace-join" size="small" variant={inactive ? 'secondary' : 'outline'} disabled={inactive || isActing}
              className="pointer-events-auto shrink-0" onClick={onAction}>
              {localize(actionLabels[status] ?? actionLabels.join)}
            </Button>
          }
        />
      </div>
    </article>
  );
}
