// Product thumbnails. The demo data has no product photos, so each product
// is shown with a drawing for its category.
import bakery from "../mobile/assets/products/bakery.svg";
import drink from "../mobile/assets/products/drink.svg";
import empty from "../mobile/assets/products/empty.svg";
import food from "../mobile/assets/products/food.svg";
import supply from "../mobile/assets/products/supply.svg";

export const PRODUCT_IMAGE_FALLBACK: string = empty;

const BY_CATEGORY: Record<string, string> = {
  베이커리: bakery,
  푸드: food,
  음료: drink,
  소모품: supply,
};

// name -> category, filled from the product list the backend returns
const categoryByName = new Map<string, string>();

const normalize = (name: string) => name.replace(/\s+/g, "").toLowerCase();

export function registerProductCategories(
  products: ReadonlyArray<{ name: string; category: string }>,
): void {
  for (const product of products) {
    categoryByName.set(normalize(product.name), product.category);
  }
}

export function getProductImageByCategory(category?: string | null): string {
  return (category && BY_CATEGORY[category]) || PRODUCT_IMAGE_FALLBACK;
}

export function getProductImageByName(name?: string | null): string {
  if (!name) return PRODUCT_IMAGE_FALLBACK;
  return getProductImageByCategory(categoryByName.get(normalize(name)));
}
