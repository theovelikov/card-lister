import { createContext, useCallback, useContext, useState, type ReactNode } from "react";

export interface PokemonOverlay {
  id: string;
  name: string;
  pokedexNumber: number;
  imageUrl: string;
}

const SPRITE_BASE = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork";

function spriteUrl(pokedexNumber: number) {
  return `${SPRITE_BASE}/${pokedexNumber}.png`;
}

export const POKEMON_OVERLAYS: PokemonOverlay[] = [
  { id: "snorlax", name: "Snorlax", pokedexNumber: 143, imageUrl: spriteUrl(143) },
  { id: "pikachu", name: "Pikachu", pokedexNumber: 25, imageUrl: spriteUrl(25) },
  { id: "charizard", name: "Charizard", pokedexNumber: 6, imageUrl: spriteUrl(6) },
  { id: "gengar", name: "Gengar", pokedexNumber: 94, imageUrl: spriteUrl(94) },
  { id: "eevee", name: "Eevee", pokedexNumber: 133, imageUrl: spriteUrl(133) },
  { id: "mewtwo", name: "Mewtwo", pokedexNumber: 150, imageUrl: spriteUrl(150) },
  { id: "bulbasaur", name: "Bulbasaur", pokedexNumber: 1, imageUrl: spriteUrl(1) },
  { id: "gyarados", name: "Gyarados", pokedexNumber: 130, imageUrl: spriteUrl(130) },
  { id: "dragonite", name: "Dragonite", pokedexNumber: 149, imageUrl: spriteUrl(149) },
  { id: "lucario", name: "Lucario", pokedexNumber: 448, imageUrl: spriteUrl(448) },
];

const VALID_IDS = new Set(POKEMON_OVERLAYS.map((p) => p.id));
const STORAGE_KEY = "pokemon-lister-overlay";

interface BackgroundOverlayContextValue {
  overlayId: string | null;
  overlay: PokemonOverlay | null;
  setOverlay: (id: string | null) => void;
}

const BackgroundOverlayContext = createContext<BackgroundOverlayContextValue | null>(null);

export function BackgroundOverlayProvider({ children }: { children: ReactNode }) {
  const [overlayId, setOverlayId] = useState<string | null>(() => {
    const stored = localStorage.getItem(STORAGE_KEY);
    if (stored && VALID_IDS.has(stored)) return stored;
    return null;
  });

  const setOverlay = useCallback((id: string | null) => {
    setOverlayId(id);
    if (id) {
      localStorage.setItem(STORAGE_KEY, id);
    } else {
      localStorage.removeItem(STORAGE_KEY);
    }
  }, []);

  const overlay = overlayId ? (POKEMON_OVERLAYS.find((p) => p.id === overlayId) ?? null) : null;

  return (
    <BackgroundOverlayContext.Provider value={{ overlayId, overlay, setOverlay }}>
      {children}
    </BackgroundOverlayContext.Provider>
  );
}

export function useBackgroundOverlay() {
  const ctx = useContext(BackgroundOverlayContext);
  if (!ctx) throw new Error("useBackgroundOverlay must be used within BackgroundOverlayProvider");
  return ctx;
}
