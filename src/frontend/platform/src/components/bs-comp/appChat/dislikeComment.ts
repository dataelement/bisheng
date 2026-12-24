/** ChatMessage.liked: 0 unrated / 1 liked / 2 disliked. */
export const DISLIKED = 2;

/**
 * The reason a user gave when disliking an answer, or '' when there is none.
 * `remark` keeps the old text after a dislike is withdrawn, and also stores the
 * `break_answer` marker of an interrupted answer; neither is a current comment.
 */
export function getDislikeComment(liked: unknown, remark: unknown): string {
    if (liked !== DISLIKED || typeof remark !== 'string' || remark === 'break_answer') return '';
    return remark.trim();
}
