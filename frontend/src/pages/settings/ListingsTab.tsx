import Select, { type SelectOption } from "@/components/ui/Select";
import { CONDITIONS } from "@/types";
import { useCallback, useMemo, useRef } from "react";
import { useOutletContext } from "react-router-dom";
import type { SettingsOutletContext } from "../SettingsPage";

const TEMPLATE_TOKENS = [
  { token: "{brand}", label: "Game", example: "Pokemon" },
  { token: "{name}", label: "Name", example: "Charizard" },
  { token: "{card_number}", label: "Card Number", example: "4/102" },
  { token: "{set_name}", label: "Set", example: "Base Set" },
  { token: "{set}", label: "Set Code", example: "SVI" },
  { token: "{rarity}", label: "Rarity", example: "Rare Holo" },
  { token: "{finish}", label: "Finish", example: "Holo" },
  { token: "{condition}", label: "Condition", example: "NM" },
];

export default function ListingsTab() {
  const { s, update } = useOutletContext<SettingsOutletContext>();
  const templateInputRef = useRef<HTMLInputElement>(null);

  const conditionOptions = useMemo<SelectOption[]>(
    () => CONDITIONS.map((c) => ({ label: c.label, value: c.label })),
    []
  );

  const insertToken = useCallback(
    (token: string) => {
      const input = templateInputRef.current;
      if (!input) {
        update({ title_template: s.title_template + " " + token });
        return;
      }
      const start = input.selectionStart ?? s.title_template.length;
      const end = input.selectionEnd ?? start;
      const before = s.title_template.slice(0, start);
      const after = s.title_template.slice(end);
      const needsSpace = before.length > 0 && !before.endsWith(" ");
      const newValue = before + (needsSpace ? " " : "") + token + after;
      update({ title_template: newValue });
      requestAnimationFrame(() => {
        const pos = start + token.length + (needsSpace ? 1 : 0);
        input.setSelectionRange(pos, pos);
        input.focus();
      });
    },
    [s.title_template, update]
  );

  const titlePreview = useMemo(() => {
    let preview = s.title_template;
    const exampleData: Record<string, string> = {
      "{brand}": "Pokemon",
      "{name}": "Charizard",
      "{card_number}": "4/102",
      "{set_name}": "Base Set",
      "{set}": "SVI",
      "{rarity}": "Rare Holo",
      "{finish}": "Holo",
      "{condition}": "NM",
    };
    for (const [token, val] of Object.entries(exampleData)) {
      preview = preview.split(token).join(val);
    }
    return preview.replace(/\s+/g, " ").trim();
  }, [s.title_template]);

  return (
    <div className="space-y-6">
      <div>
        <h2 className="text-lg font-semibold text-content-primary">Listing Defaults</h2>
        <p className="mt-1 text-sm text-content-muted">Default values applied to newly identified cards.</p>
      </div>

      <div className="max-w-xs">
        <label className="block text-sm font-medium text-content-secondary">Default Condition</label>
        <Select
          options={conditionOptions}
          value={s.default_condition}
          onChange={(val) => {
            if (!val) return;
            const opt = CONDITIONS.find((c) => c.label === val);
            if (opt) {
              update({
                default_condition: opt.label,
                default_condition_id: opt.id,
              });
            }
          }}
          isSearchable={false}
          className="mt-1"
        />
      </div>

      <div>
        <label className="block text-sm font-medium text-content-secondary">Title Template</label>
        <input
          ref={templateInputRef}
          type="text"
          value={s.title_template}
          onChange={(e) => update({ title_template: e.target.value })}
          className="input-field mt-1"
          placeholder="{brand} {name} {card_number} {set_name} {rarity} {finish} English"
        />
        <div className="mt-2 flex flex-wrap gap-1.5">
          {TEMPLATE_TOKENS.map((t) => (
            <button
              key={t.token}
              onClick={() => insertToken(t.token)}
              className="inline-flex items-center rounded border border-border bg-transparent px-2 py-1 text-xs text-content-secondary transition-colors hover:bg-elevated hover:text-content-primary"
              title={`Insert ${t.token} (e.g. "${t.example}")`}
            >
              {t.label}
              <span className="ml-1 text-content-faint">{t.token}</span>
            </button>
          ))}
        </div>
        {titlePreview && (
          <div className="mt-3 rounded-lg border border-border bg-inset px-3 py-2">
            <span className="text-xs font-medium text-content-muted">Preview: </span>
            <span className="text-sm text-content-secondary">
              {titlePreview.length > 80 ? titlePreview.slice(0, 77) + "..." : titlePreview}
            </span>
            <span className="ml-2 text-xs text-content-faint">{titlePreview.length}/80</span>
          </div>
        )}
      </div>

      <div>
        <h3 className="text-sm font-medium text-content-secondary">Item location</h3>
        <p className="mt-0.5 text-xs text-content-muted">
          Where your cards ship from. eBay shows this on listings and needs it to create new ones.
        </p>
        <div className="mt-2 grid max-w-lg gap-3 sm:grid-cols-[1fr_10rem]">
          <label className="block text-xs text-content-muted">
            City, state
            <input
              type="text"
              value={s.item_location ?? ""}
              onChange={(e) => update({ item_location: e.target.value })}
              className="input-field mt-1"
              placeholder="Springfield, IL"
              autoComplete="address-level2"
            />
          </label>
          <label className="block text-xs text-content-muted">
            ZIP / postal code
            <input
              type="text"
              value={s.item_postal_code ?? ""}
              onChange={(e) => update({ item_postal_code: e.target.value })}
              className="input-field mt-1"
              placeholder="62701"
              autoComplete="postal-code"
            />
          </label>
        </div>
      </div>
    </div>
  );
}
