import type { ReactNode } from "react";
import { Link } from "react-router-dom";

/** A plain "this is not here" screen with a way out. Used for unknown addresses and missing jobs. */
export function NotFound({
  title = "Page not found",
  children = "That address does not exist. It may have been mistyped or moved.",
  homeLabel = "Go home",
  extra,
}: {
  title?: string;
  children?: ReactNode;
  homeLabel?: string;
  extra?: ReactNode;
}) {
  return (
    <main className="not-found" role="main">
      <h1>{title}</h1>
      <p>{children}</p>
      <div className="not-found-actions">
        <Link to="/" className="btn btn-primary">
          {homeLabel}
        </Link>
        {extra}
      </div>
    </main>
  );
}
