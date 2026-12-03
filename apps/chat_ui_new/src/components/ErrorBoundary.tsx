/**
 * ErrorBoundary — catches runtime component tree errors and displays a fallback.
 * Spec: UI_SPEC.md 4.5.
 */
import { Component, type ErrorInfo, type ReactNode } from 'react';
import { Button } from './Button';

export interface ErrorBoundaryProps {
  children: ReactNode;
  fallback?: ReactNode;
}

export interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  override state: ErrorBoundaryState = {
    hasError: false,
    error: null,
  };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return { hasError: true, error };
  }

  override componentDidCatch(_error: Error, _errorInfo: ErrorInfo) {
    // Errors are captured in state and presented via the fallback UI.
  }

  handleRetry = () => {
    this.setState({ hasError: false, error: null });
  };

  override render() {
    if (this.state.hasError) {
      if (this.props.fallback) {
        return this.props.fallback;
      }

      return (
        <div
          role="alert"
          className="flex flex-col items-center justify-center gap-3 p-8 text-center bg-panel border border-danger/20 rounded-md m-4"
        >
          <div className="text-sm font-semibold text-danger">Something went wrong</div>
          <p className="text-xs text-ink-dim max-w-md break-words">
            {this.state.error?.message || 'An unexpected error occurred.'}
          </p>
          <Button variant="secondary" size="sm" onClick={this.handleRetry}>
            Try again
          </Button>
        </div>
      );
    }

    return this.props.children;
  }
}
