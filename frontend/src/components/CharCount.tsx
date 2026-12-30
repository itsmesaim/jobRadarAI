/** "70/80" under a box, shown only when the limit is near or passed. */
export function CharCount({ value, max }: { value: string; max: number }) {
  if (value.length < max * 0.8) return null;
  const over = value.length > max;
  return (
    <small className={over ? "s2-error" : "s2-note"} role="status">
      {value.length}/{max}
      {over && " characters, over the limit"}
    </small>
  );
}
