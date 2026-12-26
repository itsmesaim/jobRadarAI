/** Small status next to the page title: "Ready", or how many required items are left. */
export function ReadyChip({ missing, onClick }: { missing: number; onClick?: () => void }) {
  if (missing <= 0) return <span className="s2-chip">Ready</span>;
  return (
    <button type="button" className="s2-chip is-todo" onClick={onClick}>
      {missing} left
    </button>
  );
}
