import { useEffect, useState } from "react";

/**
 * Delays showing transient loading UI (e.g. cold skeletons) until `active` stays
 * true past `delayMs`, preventing distracting flashes on sub-300ms responses.
 */
export function useDelayedVisible(active: boolean, delayMs = 300): boolean {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    if (!active) {
      setVisible(false);
      return;
    }
    const timer = window.setTimeout(() => setVisible(true), delayMs);
    return () => window.clearTimeout(timer);
  }, [active, delayMs]);

  return active && visible;
}
