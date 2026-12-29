import { createSignal, type Accessor } from "solid-js";
import { readLS, writeLS } from "~/lib/storage";

const COLLAPSED_KEY = "heph.mail.folders.collapsed";

const [collapsed, setCollapsed] = createSignal(readLS(COLLAPSED_KEY) === "1");

/** Whether the operator closed the folder column. Kept across visits and accounts. */
export const foldersCollapsed: Accessor<boolean> = collapsed;

export function setFoldersCollapsed(next: boolean): void {
  setCollapsed(next);
  writeLS(COLLAPSED_KEY, next ? "1" : "0");
}
