import { lazy, type ComponentType } from "react";

const restockModules = import.meta.glob<{ default: ComponentType }>("./RestockPage.tsx");
const loadRestock = restockModules["./RestockPage.tsx"];

export const RestockPage = loadRestock ? lazy(loadRestock) : null;
