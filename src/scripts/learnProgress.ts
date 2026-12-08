// Learn SPADE — per-browser progress, kept in localStorage.
// Shape: { [lessonSlug]: string[] }  (ids of the solved challenges)

const KEY = "spade-learn-progress-v1";
export const PROGRESS_EVENT = "spade-learn:progress";

export function readProgress(): Record<string, string[]> {
  try {
    const data = JSON.parse(localStorage.getItem(KEY) || "{}");
    return data && typeof data === "object" ? data : {};
  } catch {
    return {};
  }
}

export function solvedIn(slug: string): string[] {
  const list = readProgress()[slug];
  return Array.isArray(list) ? list : [];
}

export function markSolved(slug: string, id: string) {
  const data = readProgress();
  const set = new Set(Array.isArray(data[slug]) ? data[slug] : []);
  set.add(id);
  data[slug] = [...set];
  try {
    localStorage.setItem(KEY, JSON.stringify(data));
  } catch {
    // Storage unavailable (private mode): progress just won't persist.
  }
  window.dispatchEvent(new CustomEvent(PROGRESS_EVENT));
}
