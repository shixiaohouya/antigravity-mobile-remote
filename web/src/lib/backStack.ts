/**
 * LIFO browser-history back stack so Android hardware/gesture Back cleanly dismisses
 * the topmost lightbox, bottom sheet, popover, or ChatView one layer at a time instead
 * of immediately exiting the standalone PWA. Zero impact on iOS swipe-back animations.
 */

import { useEffect, useRef } from "react";

interface BackEntry {
  id: number;
  onBack: () => void;
  poppedByBrowser: boolean;
}

const stack: BackEntry[] = [];
let nextId = 1;
let listenerBound = false;
let pendingSyntheticBacks = 0;

function readStateBackId(state: unknown): number | null {
  if (!state || typeof state !== "object") return null;
  const raw = (state as { agyBackId?: unknown }).agyBackId;
  return typeof raw === "number" ? raw : null;
}

function handlePopState(): void {
  if (pendingSyntheticBacks > 0) {
    pendingSyntheticBacks -= 1;
    return;
  }
  const top = stack.pop();
  if (!top) return;
  top.poppedByBrowser = true;
  try {
    top.onBack();
  } catch {
    // ignore consumer callback errors so stack stays consistent
  }
}

function ensureBound(): void {
  if (listenerBound || typeof window === "undefined") return;
  window.addEventListener("popstate", handlePopState);
  listenerBound = true;
}

export function pushBackHandler(onBack: () => void): () => void {
  if (typeof window === "undefined" || !window.history?.pushState) {
    return () => {};
  }
  ensureBound();
  const id = nextId;
  nextId += 1;
  const entry: BackEntry = { id, onBack, poppedByBrowser: false };
  stack.push(entry);
  try {
    const prevState =
      window.history.state && typeof window.history.state === "object"
        ? (window.history.state as Record<string, unknown>)
        : {};
    window.history.pushState({ ...prevState, agyBackId: id }, "");
  } catch {
    // Some restricted sandboxes block pushState; still safe to pop cleanly
    const idx = stack.indexOf(entry);
    if (idx >= 0) stack.splice(idx, 1);
    return () => {};
  }

  let released = false;
  return () => {
    if (released) return;
    released = true;
    const idx = stack.indexOf(entry);
    if (idx >= 0) {
      stack.splice(idx, 1);
    }
    if (!entry.poppedByBrowser && readStateBackId(window.history.state) === id) {
      pendingSyntheticBacks += 1;
      try {
        window.history.back();
      } catch {
        pendingSyntheticBacks = Math.max(0, pendingSyntheticBacks - 1);
      }
    }
  };
}

/** Register an Android/browser Back-button dismiss handler while `active` is true. */
export function useBackHandler(active: boolean, onBack: () => void): void {
  const cbRef = useRef(onBack);
  cbRef.current = onBack;

  useEffect(() => {
    if (!active) return;
    return pushBackHandler(() => cbRef.current());
  }, [active]);
}
