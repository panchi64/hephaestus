/** Every asset id the interface prints, in one `HEPH-<SUBSYSTEM>-<SEQ>` scheme (§11).
 *  Declare an id here, never inline at its call site. */
export const ASSET_IDS = {
  auth: "HEPH-AUTH-01",
  privateArea: "HEPH-PRV-01",
  notFound: "HEPH-ERR-404",
} as const;

export type AssetId = (typeof ASSET_IDS)[keyof typeof ASSET_IDS];
