import {
  createTelecomSubscriber,
  executeTelecomSimSwap,
  fetchTelecomSubscriber,
  fetchTelecomSubscriberCDRs,
  rateTelecomCDR,
  updateTelecomSubscriberStatus,
} from "../api";
import { demoCreateSubscriber, demoGetSubscriber, demoListCdrs, demoRateCdr, demoSimSwap, demoUpdateStatus } from "./telecomDemo";

/** The telecom calls the view makes: the real API on a normal site. */
export const REAL_TELECOM_API = {
  createTelecomSubscriber,
  fetchTelecomSubscriber,
  fetchTelecomSubscriberCDRs,
  updateTelecomSubscriberStatus,
  executeTelecomSimSwap,
  rateTelecomCDR,
};

/** The same calls answered from the tab-only demo copy, for the read-only public site. Defect switches are ignored. */
// The demo answers have the same fields as the server's; optional ones are typed loosely on the client.
const later = <T>(run: () => unknown) => Promise.resolve().then(run) as Promise<T>;

export const DEMO_TELECOM_API: typeof REAL_TELECOM_API = {
  createTelecomSubscriber: (s) => later(() => demoCreateSubscriber(s)),
  fetchTelecomSubscriber: (m) => later(() => demoGetSubscriber(m)),
  fetchTelecomSubscriberCDRs: (m) => later(() => demoListCdrs(m)),
  updateTelecomSubscriberStatus: (m, t) => later(() => demoUpdateStatus(m, t)),
  executeTelecomSimSwap: (m, b) => later(() => demoSimSwap(m, b)),
  rateTelecomCDR: (c) => later(() => demoRateCdr(c)),
};
