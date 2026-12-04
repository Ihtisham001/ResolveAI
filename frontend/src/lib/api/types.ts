/**
 * Readable names for the generated API types (./schema.d.ts, from the backend's OpenAPI document).
 * Regenerate after a backend API change with `infra/scripts/export-openapi.sh` (repo root).
 */

import type { components, paths } from "./schema";

export type { components, paths };

export type Schemas = components["schemas"];

// Auth (P2-T3, P2-T5): the endpoints the session layer and auth pages use.
export type LoginRequest = Schemas["LoginRequest"];
export type OrganizationSignupRequest = Schemas["OrganizationSignupRequest"];
export type CustomerRegistrationRequest = Schemas["CustomerRegistrationRequest"];
export type InvitationAccept = Schemas["InvitationAccept"];
export type TokenResponse = Schemas["TokenResponse"];
export type MeResponse = Schemas["MeResponse"];

// Customer portal (P3-T3 to P3-T6).
export type CustomerStatus = Schemas["CustomerTicketSummary"]["status"];
export type CustomerTicketSummary = Schemas["CustomerTicketSummary"];
export type CustomerTicket = Schemas["CustomerTicket"];
export type CustomerMessage = Schemas["CustomerMessage"];
export type AttachmentOut = Schemas["AttachmentOut"];
export type CategoryRef = Schemas["CategoryRef"];
export type FeedbackCreate = Schemas["FeedbackCreate"];
export type FeedbackOut = Schemas["FeedbackOut"];
export type CustomerTicketPage = Schemas["Page_CustomerTicketSummary_"];
export type CustomerMessagePage = Schemas["Page_CustomerMessage_"];
export type CustomerSort = NonNullable<
  NonNullable<paths["/api/v1/portal/tickets"]["get"]["parameters"]["query"]>["sort"]
>;
