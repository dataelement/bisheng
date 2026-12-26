export function highlight(text: string, word: string, located = false) {
  if (!word) return text;
  const pieces = text.split(new RegExp('(' + word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'gi'));
  return pieces.map((part, index) =>
    index % 2 ? (
      <strong
        key={index}
        className={located ? 'rounded bg-orange-200/70 font-semibold' : 'font-semibold text-blue-500'}
      >
        {part}
      </strong>
    ) : (
      part
    ),
  );
}
