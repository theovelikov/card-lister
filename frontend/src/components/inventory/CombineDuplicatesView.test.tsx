import type { CombinableGroup, CombinableGroupsResponse, CombineResult, FuzzyCombinableGroup } from "@/types";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { CombineDuplicatesView } from "./CombineDuplicatesView";

function makeGroup(id: string, dupIds: string[]): CombinableGroup {
  return {
    title: `Card ${id}`,
    total_quantity: 1 + dupIds.length,
    primary: { item_id: id, sku: `SKU-${id}`, price: 1.0, quantity: 1 },
    duplicates: dupIds.map((d) => ({
      item_id: d,
      sku: `SKU-${d}`,
      price: 1.0,
      quantity: 1,
    })),
  };
}

function mockFetchResponses(...responses: unknown[]) {
  const fetchSpy = vi.spyOn(globalThis, "fetch");
  for (const body of responses) {
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify(body), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
  }
  return fetchSpy;
}

const groupsResponse = (groups: CombinableGroup[]): CombinableGroupsResponse => ({
  groups,
  fuzzy_groups: [],
});

const combineResult: CombineResult = { new_quantity: 2, ended: 1 };

beforeEach(() => {
  // Every request must be mocked, including reconciliation after a combine.
  vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("Unexpected fetch"));
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe("CombineDuplicatesView", () => {
  it("handles two concurrent combines without losing either removal", async () => {
    const g1 = makeGroup("A", ["A2"]);
    const g2 = makeGroup("B", ["B2"]);

    let resolveA!: (v: Response) => void;
    let resolveB!: (v: Response) => void;
    const promiseA = new Promise<Response>((r) => {
      resolveA = r;
    });
    const promiseB = new Promise<Response>((r) => {
      resolveB = r;
    });
    let resolveOlderGroups!: (response: Response) => void;
    const olderGroups = new Promise<Response>((resolve) => {
      resolveOlderGroups = resolve;
    });

    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify(groupsResponse([g1, g2])), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    fetchSpy.mockReturnValueOnce(promiseA);
    fetchSpy.mockReturnValueOnce(promiseB);
    fetchSpy.mockReturnValueOnce(olderGroups);
    fetchSpy.mockRejectedValueOnce(new Error("Offline"));

    await act(async () => {
      render(<CombineDuplicatesView visible />);
    });

    expect(screen.getByText("Card A")).toBeInTheDocument();
    expect(screen.getByText("Card B")).toBeInTheDocument();

    const combineButtons = screen.getAllByRole("button", { name: "Combine" });
    expect(combineButtons).toHaveLength(2);

    // Click both combine buttons without awaiting
    await act(async () => {
      await userEvent.click(combineButtons[0]);
      await userEvent.click(combineButtons[1]);
    });

    // Both should show spinners
    expect(screen.getAllByText("Combining...")).toHaveLength(2);

    // Resolve first combine
    await act(async () => {
      resolveA(
        new Response(JSON.stringify(combineResult), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    });

    // A removed, B still combining
    await waitFor(() => {
      expect(screen.queryByText("Card A")).not.toBeInTheDocument();
    });
    expect(screen.getByText("Combining...")).toBeInTheDocument();

    // Resolve second combine
    await act(async () => {
      resolveB(
        new Response(JSON.stringify(combineResult), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        })
      );
    });

    await waitFor(() => {
      expect(screen.queryByText("Card B")).not.toBeInTheDocument();
    });

    // A's reconciliation predates B's success and must not restore B, even
    // when the newer reconciliation fails.
    await act(async () => {
      resolveOlderGroups(new Response(JSON.stringify(groupsResponse([g2]))));
    });
    expect(screen.queryByText("Card A")).not.toBeInTheDocument();
    expect(screen.queryByText("Card B")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it("keeps group on failed combine and shows error", async () => {
    const g1 = makeGroup("A", ["A2"]);
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify(groupsResponse([g1])), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      })
    );
    fetchSpy.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "eBay error" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      })
    );

    await act(async () => {
      render(<CombineDuplicatesView visible />);
    });

    const btn = screen.getByRole("button", { name: "Combine" });
    await act(async () => {
      await userEvent.click(btn);
    });

    expect(screen.getByText("Card A")).toBeInTheDocument();
  });

  it("shows a load error instead of an empty result and retries", async () => {
    const onCountChange = vi.fn();
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(new Error("Offline"));
    render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

    expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load duplicate groups.");
    expect(screen.queryByText("No duplicates to combine")).not.toBeInTheDocument();
    expect(onCountChange).not.toHaveBeenCalled();

    mockFetchResponses(groupsResponse([makeGroup("A", ["A2"])]));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Card A")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(onCountChange).toHaveBeenLastCalledWith(1);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it.each(["Unhide", "Unhide All"])("refreshes groups and counts after %s", async (buttonName) => {
    const onCountChange = vi.fn();
    const fetchSpy = mockFetchResponses(
      { ...groupsResponse([]), hidden_count: 1 },
      { items: [{ item_id: "A2", title: "Hidden card", hidden_at: "2026-09-01T00:00:00Z" }], total: 1 },
      { unhidden: 1 },
      { ...groupsResponse([makeGroup("A", ["A2"])]), hidden_count: 0 }
    );
    render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

    await userEvent.click(await screen.findByRole("button", { name: "Hidden 1" }));
    await userEvent.click(await screen.findByRole("button", { name: buttonName }));

    expect(await screen.findByText("No hidden listings")).toBeInTheDocument();
    await userEvent.click(await screen.findByRole("button", { name: "Groups 1" }));
    expect(screen.getByText("Card A")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hidden" })).toBeInTheDocument();
    expect(onCountChange).toHaveBeenLastCalledWith(1);
    expect(fetchSpy).toHaveBeenCalledTimes(4);
    expect(fetchSpy.mock.calls[3][0]).toContain("/inventory/combinable");
  });

  it("discards an edited title's old group while loading and uses the new matching groups", async () => {
    const onCountChange = vi.fn();
    const fetchSpy = mockFetchResponses(groupsResponse([makeGroup("A", ["A2"])]), { status: "ok" });
    let resolveGroups!: (response: Response) => void;
    fetchSpy.mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        resolveGroups = resolve;
      })
    );
    render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

    await screen.findByText("Card A");
    await userEvent.click(screen.getAllByTitle("Edit listing")[0]);
    await userEvent.clear(screen.getByRole("textbox"));
    await userEvent.type(screen.getByRole("textbox"), "Card B");
    await userEvent.click(screen.getByRole("button", { name: "Save to eBay" }));

    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(3));
    expect(screen.queryByText("Card A")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Combine" })).not.toBeInTheDocument();
    expect(onCountChange).toHaveBeenLastCalledWith(0);

    await act(async () => {
      resolveGroups(new Response(JSON.stringify(groupsResponse([makeGroup("B", ["A"]), makeGroup("C", ["A2"])]))));
    });

    expect(screen.getByText("Card B")).toBeInTheDocument();
    expect(screen.getByText("Card C")).toBeInTheDocument();
    expect(screen.queryByText("Card A")).not.toBeInTheDocument();
    expect(onCountChange).toHaveBeenLastCalledWith(2);
  });

  it("keeps a condition-edited fuzzy group invalidated after refetch failure until Retry succeeds", async () => {
    const group = makeGroup("A", ["A2"]);
    const fuzzy: FuzzyCombinableGroup = {
      primary: { ...group.primary, title: "Fuzzy card A", condition: "NM" },
      duplicates: [{ ...group.duplicates[0], condition: "NM" }],
      total_quantity: group.total_quantity,
      titles: ["Fuzzy card A"],
      match_type: "aspects",
    };
    const onCountChange = vi.fn();
    const fetchSpy = mockFetchResponses({ groups: [makeGroup("B", ["B2"])], fuzzy_groups: [fuzzy] }, { status: "ok" });
    fetchSpy.mockRejectedValueOnce(new Error("Offline"));
    render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

    await screen.findByText("Fuzzy card A");
    await userEvent.click(screen.getAllByTitle("Edit listing")[3]);
    await userEvent.selectOptions(screen.getByRole("combobox"), "LP");
    await userEvent.click(screen.getByRole("button", { name: "Save to eBay" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load duplicate groups.");
    expect(screen.queryByText("Fuzzy card A")).not.toBeInTheDocument();
    expect(screen.getByText("Card B")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Combine" })).toHaveLength(1);
    expect(onCountChange).toHaveBeenLastCalledWith(1);

    mockFetchResponses(groupsResponse([makeGroup("B", ["B2"]), makeGroup("C", ["A2"])]));
    await userEvent.click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Card C")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.queryByText("Fuzzy card A")).not.toBeInTheDocument();
    expect(onCountChange).toHaveBeenLastCalledWith(2);
  });

  it("preserves groups and updated quantities when a non-identity edit's silent refetch fails", async () => {
    const onCountChange = vi.fn();
    const fetchSpy = mockFetchResponses(groupsResponse([makeGroup("A", ["A2"])]), { status: "ok" });
    fetchSpy.mockRejectedValueOnce(new Error("Offline"));
    render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

    await screen.findByText("Card A");
    await userEvent.click(screen.getAllByTitle("Edit listing")[0]);
    const quantity = screen.getAllByRole("spinbutton")[1];
    await userEvent.clear(quantity);
    await userEvent.type(quantity, "3");
    await userEvent.click(screen.getByRole("button", { name: "Save to eBay" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load duplicate groups.");
    expect(screen.getByText("Card A")).toBeInTheDocument();
    expect(screen.getByText("qty 3")).toBeInTheDocument();
    expect(screen.getByText("4 total cards → 1 listing with qty 4")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Combine" })).toBeEnabled();
    expect(onCountChange).toHaveBeenLastCalledWith(1);
    expect(fetchSpy).toHaveBeenCalledTimes(3);
  });

  it("ignores an older refetch that would restore stale membership after an identity edit fails to reload", async () => {
    const initial = groupsResponse([makeGroup("A", ["A2"])]);
    const fetchSpy = mockFetchResponses(initial, { status: "ok" });
    let resolveOlderGroups!: (response: Response) => void;
    fetchSpy.mockReturnValueOnce(
      new Promise<Response>((resolve) => {
        resolveOlderGroups = resolve;
      })
    );
    mockFetchResponses({ status: "ok" });
    fetchSpy.mockRejectedValueOnce(new Error("Offline"));
    render(<CombineDuplicatesView visible />);

    await screen.findByText("Card A");
    await userEvent.click(screen.getAllByTitle("Edit listing")[0]);
    const price = screen.getAllByRole("spinbutton")[0];
    await userEvent.clear(price);
    await userEvent.type(price, "2");
    await userEvent.click(screen.getByRole("button", { name: "Save to eBay" }));
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(3));

    await userEvent.click(screen.getAllByTitle("Edit listing")[0]);
    await userEvent.selectOptions(screen.getByRole("combobox"), "LP");
    await userEvent.click(screen.getByRole("button", { name: "Save to eBay" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Failed to load duplicate groups.");

    await act(async () => {
      resolveOlderGroups(new Response(JSON.stringify(initial)));
    });

    expect(screen.queryByText("Card A")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Combine" })).not.toBeInTheDocument();
    expect(screen.queryByText("No duplicates to combine")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });

  it.each(["hide", "end"])(
    "invalidates a pending group load after %s succeeds without leaving loading stuck",
    async (action) => {
      const initial = { ...groupsResponse([makeGroup("A", ["B"])]), hidden_count: 0 };
      const fetchSpy = mockFetchResponses(initial);
      let resolveMutation!: (response: Response) => void;
      let resolveOlderGroups!: (response: Response) => void;
      fetchSpy.mockReturnValueOnce(
        new Promise<Response>((resolve) => {
          resolveMutation = resolve;
        })
      );
      fetchSpy.mockReturnValueOnce(
        new Promise<Response>((resolve) => {
          resolveOlderGroups = resolve;
        })
      );
      const onCountChange = vi.fn();
      const { rerender } = render(<CombineDuplicatesView visible onCountChange={onCountChange} />);

      await screen.findByText("Card A");
      if (action === "hide") {
        await userEvent.click(screen.getAllByTitle("Hide from duplicate detection")[1]);
      } else {
        await userEvent.click(screen.getAllByTitle("Edit listing")[1]);
        await userEvent.click(screen.getByRole("button", { name: "End Listing" }));
        await userEvent.click(screen.getByRole("button", { name: "Confirm End" }));
      }
      await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));

      // Revisiting the tab starts a blocking GET while the mutation is pending.
      rerender(<CombineDuplicatesView visible={false} onCountChange={onCountChange} />);
      rerender(<CombineDuplicatesView visible onCountChange={onCountChange} />);
      await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(3));
      expect(screen.queryByText("Card A")).not.toBeInTheDocument();

      await act(async () => {
        resolveMutation(new Response(JSON.stringify(action === "hide" ? { hidden: 1 } : { status: "ok" })));
      });

      // The invalidated GET can remain pending without keeping the spinner up.
      expect(screen.getByText("No duplicates to combine")).toBeInTheDocument();
      expect(onCountChange).toHaveBeenLastCalledWith(0);
      if (action === "hide") expect(screen.getByRole("button", { name: "Hidden 1" })).toBeInTheDocument();

      await act(async () => {
        resolveOlderGroups(new Response(JSON.stringify(initial)));
      });

      expect(screen.getByText("No duplicates to combine")).toBeInTheDocument();
      expect(screen.queryByText("Card A")).not.toBeInTheDocument();
      expect(onCountChange).toHaveBeenLastCalledWith(0);
      if (action === "hide") expect(screen.getByRole("button", { name: "Hidden 1" })).toBeInTheDocument();
    }
  );
});
