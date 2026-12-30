export function highlight(text: string, word: string, located = false, active = true) {
  if (!word) return text;
  const pieces = text.split(new RegExp('(' + word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'gi'));
  return pieces.map((part, index) =>
    index % 2 ? (
      <span
        key={index}
        data-search-match={located || undefined}
        className={located ? (active ? 'bg-blue-500/[0.50]' : undefined) : 'font-medium text-blue-500'}
      >
        {part}
      </span>
    ) : (
      part
    ),
  );
}
