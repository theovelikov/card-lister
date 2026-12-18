export interface DevGated {
  devOnly?: boolean;
}

export function visibleForMode<T extends DevGated>(items: readonly T[], devMode: boolean): T[] {
  return items.filter((item) => devMode || !item.devOnly);
}
