import { Component, type ErrorInfo, type ReactNode } from "react";
import { reportRenderError } from "../sentry";

interface ErrorBoundaryProps {
  /** Shown in the fallback, e.g. "FinTech". */
  name: string;
  children: ReactNode;
}

interface ErrorBoundaryState {
  error: Error | null;
}

/**
 * Keeps a render crash inside one view: the rest of the app stays usable and
 * the user can try the view again without reloading the page.
 */
export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { error };
  }

  override componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`[${this.props.name}] view crashed`, error, info.componentStack);
    reportRenderError(error, info.componentStack);
  }

  private reset = () => this.setState({ error: null });

  override render() {
    if (this.state.error) {
      return (
        <div className="card alert alert-danger" role="alert" data-testid="view-error-boundary">
          <div>
            <strong>The {this.props.name} view hit an unexpected error.</strong>
            <div style={{ fontSize: "13px", marginTop: "4px" }}>
              The rest of the app still works. Try again, or switch to another tab.
            </div>
          </div>
          <button type="button" className="btn btn-secondary" onClick={this.reset} data-testid="view-error-boundary-retry">
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
