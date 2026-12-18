import type { Session } from "@/types";

export function buildCombinedSession(sessions: Session[], now: string): Session {
  const sorted = [...sessions].sort((a, b) => new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime());

  const allCards = sorted.flatMap((s) => s.cards);
  const combinedName = `Combined: ${sorted.map((s) => s.name).join(", ")}`.slice(0, 80);

  return {
    id: `combined-${Date.now()}`,
    name: combinedName,
    createdAt: sorted[sorted.length - 1].createdAt,
    updatedAt: now,
    cardCount: allCards.length,
    identifiedCount: allCards.filter((c) => c.status === "identified").length,
    cards: allCards,
    sessions: sorted.flatMap((s) => s.sessions),
    settings: sorted[0].settings,
    language: sorted[0].language,
    exportHistory: sorted.flatMap((s) => s.exportHistory ?? []),
  };
}
