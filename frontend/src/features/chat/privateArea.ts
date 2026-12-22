import { pinSet, privateUnlocked } from "~/features/private";

/** The Private area is known to be shut. False until its status has been read, and with no
 *  PIN set, when nothing can be in it. */
export const areaShut = (): boolean => pinSet() && !privateUnlocked();
