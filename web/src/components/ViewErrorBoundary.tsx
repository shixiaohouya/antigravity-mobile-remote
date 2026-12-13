import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertCircle, ChevronLeft, RotateCw } from "lucide-react";

interface ViewErrorBoundaryProps {
  children: ReactNode;
  title: string;
  description: string;
  retryLabel: string;
  onRetry?: () => void;
  secondaryLabel?: string;
  onSecondary?: () => void;
  resetKey?: string | number;
  onError?: (err: Error) => void;
}

interface ViewErrorBoundaryState {
  hasError: boolean;
}

/**
 * Isolates main view rendering errors behind an in-place liquid-glass RetryCard
 * so a single corrupted card or turn never white-screens the entire PWA.
 */
export class ViewErrorBoundary extends Component<
  ViewErrorBoundaryProps,
  ViewErrorBoundaryState
> {
  state: ViewErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ViewErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, _info: ErrorInfo) {
    this.props.onError?.(error);
  }

  componentDidUpdate(prevProps: ViewErrorBoundaryProps) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false });
    }
  }

  private handleRetry = () => {
    this.setState({ hasError: false });
    this.props.onRetry?.();
  };

  private handleSecondary = () => {
    this.setState({ hasError: false });
    this.props.onSecondary?.();
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div className="h-full w-full flex items-center justify-center p-6">
        <div className="lg-card rounded-[24px] p-6 max-w-sm w-full text-center">
          <div className="w-12 h-12 mx-auto rounded-[16px] bg-[#FF3B30]/10 text-[#FF3B30] flex items-center justify-center mb-3.5">
            <AlertCircle className="w-6 h-6" />
          </div>
          <h2 className="text-[16px] font-semibold text-[#1D1D1F] leading-snug">
            {this.props.title}
          </h2>
          <p className="mt-1.5 text-[13px] text-[#636366] leading-relaxed">
            {this.props.description}
          </p>
          <div className="mt-5 flex items-center justify-center gap-2.5">
            {this.props.secondaryLabel && this.props.onSecondary && (
              <button
                type="button"
                onClick={this.handleSecondary}
                className="h-10 px-4 rounded-full lg-pill text-[13px] font-medium text-[#1D1D1F] inline-flex items-center gap-1.5 active:scale-[0.97] transition-[transform,opacity,background-color] duration-150 cursor-pointer touch-manipulation"
              >
                <ChevronLeft className="w-4 h-4" />
                {this.props.secondaryLabel}
              </button>
            )}
            <button
              type="button"
              onClick={this.handleRetry}
              className="h-10 px-4 rounded-full bg-[#0071E3] text-white text-[13px] font-semibold shadow-[0_6px_16px_rgba(0,113,227,0.24)] inline-flex items-center gap-1.5 active:scale-[0.97] transition-[transform,opacity,background-color] duration-150 cursor-pointer touch-manipulation"
            >
              <RotateCw className="w-3.5 h-3.5" />
              {this.props.retryLabel}
            </button>
          </div>
        </div>
      </div>
    );
  }
}
