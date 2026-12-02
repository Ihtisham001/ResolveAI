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
