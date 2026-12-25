import { createContext, use } from "react";
import type { PageId } from "../config/pages";
import { linkTo } from "../config/pages";

export const CurrentPage = createContext<PageId>("home");

/** Gives a function that makes links from the current page. */
export function useLinks() {
  const current = use(CurrentPage);
  return { current, to: (page: PageId, hash?: string) => linkTo(current, page, hash) };
}
