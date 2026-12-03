/**
 * iOS Safari / standalone PWA reliable clipboard copy helpers.
 * Supports both synchronous text copies and Promise-backed ClipboardItem (for async fetches).
 */

export async function copyTextReliable(text: string): Promise<boolean> {
  if (!text) return false;
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fallback below
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    document.body.appendChild(ta);
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, text.length);
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch {
    return false;
  }
}

/**
 * Copy text resolved asynchronously while keeping iOS Safari's user-gesture authorization alive
 * via Promise-backed ClipboardItem (iOS 16+ / Safari 16+).
 */
export async function copyAsyncTextReliable(loader: () => Promise<string>): Promise<boolean> {
  if (typeof ClipboardItem !== "undefined" && navigator.clipboard?.write) {
    try {
      const textPromise = loader();
      const item = new ClipboardItem({
        "text/plain": textPromise.then((txt) => new Blob([txt], { type: "text/plain" })),
      });
      await navigator.clipboard.write([item]);
      return true;
    } catch {
      // Fall through to sequential copy
    }
  }
  const text = await loader();
  return copyTextReliable(text);
}
