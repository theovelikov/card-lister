export function naturalSortKey(s: string): (string | number)[] {
  return s.split(/(\d+)/).map((p) => (/^\d+$/.test(p) ? parseInt(p, 10) : p));
}

export function compareNatural(a: string, b: string): number {
  const ka = naturalSortKey(a);
  const kb = naturalSortKey(b);
  for (let i = 0; i < Math.max(ka.length, kb.length); i++) {
    const av = ka[i] ?? "";
    const bv = kb[i] ?? "";
    if (typeof av === "number" && typeof bv === "number") {
      if (av !== bv) return av - bv;
    } else {
      const cmp = String(av).localeCompare(String(bv));
      if (cmp !== 0) return cmp;
    }
  }
  return 0;
}
