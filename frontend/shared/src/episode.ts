/** DEV-742/700: the visits of one episode, linked by "this visit follows up" (DEV-741). From any
 *  visit, walk back to the first, then collect every visit that follows one already in the chain.
 *  Pass only current versions (no replaced notes). Oldest first. */
export interface EpisodeVisit { id: string; note_date: string; follows_up?: string | null }

export function episodeChain<T extends EpisodeVisit>(start: string, visits: T[]): T[] {
  const byId = new Map(visits.map((n) => [n.id, n]));
  let root = byId.get(start);
  const seen = new Set<string>();
  while (root?.follows_up && byId.has(root.follows_up) && !seen.has(root.id)) {
    seen.add(root.id);
    root = byId.get(root.follows_up);
  }
  if (!root) return [];
  const chain = new Set([root.id]);
  let grew = true;
  while (grew) {
    grew = false;
    for (const n of visits) if (n.follows_up && chain.has(n.follows_up) && !chain.has(n.id)) { chain.add(n.id); grew = true; }
  }
  return visits.filter((n) => chain.has(n.id)).sort((a, b) => a.note_date.localeCompare(b.note_date));
}
