import { missingPhotosNotice } from "./useExportPublish";

describe("missingPhotosNotice", () => {
  it("stays quiet when every card has a photo", () => {
    expect(missingPhotosNotice(0)).toBeNull();
  });

  it("tells the seller to add photos in eBay before listing", () => {
    expect(missingPhotosNotice(1)).toBe("1 card has no photo in this CSV. Add photos to it in eBay before listing.");
    expect(missingPhotosNotice(3)).toBe(
      "3 cards have no photo in this CSV. Add photos to them in eBay before listing."
    );
  });
});
