// One key per cached thing. Two spellings of the same key meant Settings saved a
// profile while the Dashboard kept showing the old copy for the 30 s stale time.
export const PREFERENCES_KEY = ["preferences"] as const;
export const CV_KEY = ["cv"] as const;
