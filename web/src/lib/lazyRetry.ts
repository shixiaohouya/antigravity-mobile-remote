import { Component, lazy, type ComponentType, type ReactNode } from "react";

const RELOAD_GUARD_KEY = "agy_chunk_reload_ts";

/**
 * Wrap React.lazy() so if a hashed JS chunk is missing after a hot server rebuild,
 * the PWA performs a single clean cache-busted reload instead of silently freezing taps.
 */
export function lazyWithChunkRetry<T extends ComponentType<any>>(
  factory: () => Promise<{ default: T }>
) {
  return lazy(async () => {
    try {
      return await factory();
    } catch (err) {
      if (typeof window !== "undefined") {
        try {
          const last = Number(window.sessionStorage.getItem(RELOAD_GUARD_KEY) || "0");
          if (Date.now() - last > 15_000) {
            window.sessionStorage.setItem(RELOAD_GUARD_KEY, String(Date.now()));
            window.location.replace(`/?_r=${Date.now()}`);
            return new Promise<{ default: T }>(() => {});
          }
        } catch {
          // ignore storage errors
        }
      }
      throw err;
    }
  });
}

interface SheetErrorBoundaryProps {
  children: ReactNode;
  onError?: () => void;
  fallback?: (reset: () => void) => ReactNode;
}

interface SheetErrorBoundaryState {
  hasError: boolean;
}

export class SheetErrorBoundary extends Component<
  SheetErrorBoundaryProps,
  SheetErrorBoundaryState
> {
  state: SheetErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): SheetErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch() {
    this.props.onError?.();
    if (!this.props.fallback) {
      // Auto-reset after a tick so the user can retry cleanly without being locked out
      window.setTimeout(() => this.setState({ hasError: false }), 1200);
    }
  }

  private reset = () => {
    this.setState({ hasError: false });
  };

  render() {
    if (this.state.hasError) {
      return this.props.fallback ? this.props.fallback(this.reset) : null;
    }
    return this.props.children;
  }
}
