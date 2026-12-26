import { Component, type ErrorInfo, type ReactNode } from "react";

/** Without this, any error while drawing a page unmounts the whole app and leaves a blank screen. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("Page crashed:", error, info.componentStack);
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <main className="not-found" role="alert">
        <h1>Something went wrong</h1>
        <p>This page failed to load. Reloading usually fixes it.</p>
        <div className="not-found-actions">
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => window.location.reload()}
          >
            Reload
          </button>
          <a href="/" className="btn btn-secondary">
            Go home
          </a>
        </div>
      </main>
    );
  }
}
