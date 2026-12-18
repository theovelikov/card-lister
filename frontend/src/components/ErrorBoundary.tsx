import { AlertTriangle, X } from "lucide-react";
import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  error: string | null;
}

export default class ErrorBoundary extends Component<Props, State> {
  state: State = { hasError: false, error: null };

  static getDerivedStateFromError(error: Error): State {
    return { hasError: true, error: error.message || "An unexpected error occurred" };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("ErrorBoundary caught an error:", error, info.componentStack);
  }

  componentDidMount() {
    window.addEventListener("error", this.handleWindowError);
    window.addEventListener("unhandledrejection", this.handleUnhandledRejection);
  }

  componentWillUnmount() {
    window.removeEventListener("error", this.handleWindowError);
    window.removeEventListener("unhandledrejection", this.handleUnhandledRejection);
  }

  private handleWindowError = (event: ErrorEvent) => {
    console.error("Uncaught error:", event.error ?? event.message);
    this.setState({
      hasError: true,
      error: event.error?.message || event.message || "An unexpected error occurred",
    });
  };

  private handleUnhandledRejection = (event: PromiseRejectionEvent) => {
    const reason = event.reason;
    const message =
      reason instanceof Error
        ? reason.message
        : typeof reason === "string"
          ? reason
          : "An unhandled promise rejection occurred";
    console.error("Unhandled promise rejection:", reason);
    this.setState({ hasError: true, error: message });
  };

  private handleDismiss = () => {
    this.setState({ hasError: false, error: null });
  };

  render() {
    const { hasError, error } = this.state;

    return (
      <>
        {hasError && (
          <div className="sticky top-0 z-50 border-b border-red-300 bg-red-50 px-4 py-3 text-red-800 dark:border-red-800 dark:bg-red-950/60 dark:text-red-200">
            <div className="mx-auto flex items-center gap-3">
              <AlertTriangle size={18} className="flex-shrink-0" />
              <p className="flex-1 text-sm font-medium">Something went wrong: {error}</p>
              <button
                onClick={this.handleDismiss}
                className="flex-shrink-0 rounded-md p-1 transition-colors hover:bg-red-200 dark:hover:bg-red-900"
                aria-label="Dismiss error"
              >
                <X size={16} />
              </button>
            </div>
          </div>
        )}
        {this.props.children}
      </>
    );
  }
}
