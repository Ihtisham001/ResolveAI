import { randomBytes } from "node:crypto";

/**
 * Random, unique test identities for E2E tests. Every value is new per call, so tests never
 * collide with each other or with data from earlier runs, and no credential is ever hard-coded.
 *
 * Values satisfy the backend's rules (docs/SECURITY_DESIGN.md §2.2): organisation slugs match
 * `^[a-z0-9-]{3,40}$`; passwords are long, random (never on the common-password list) and never
 * equal the email, its local part or the slug. Emails use the reserved `.test` domain.
 */

function hex(bytes: number): string {
  return randomBytes(bytes).toString("hex");
}

/** Lower-case letters, digits and hyphens only, so it can be used inside a slug or an email. */
function safeLabel(label: string): string {
  const cleaned = label
    .toLowerCase()
    .replace(/[^a-z0-9-]+/g, "-")
    .replace(/^-+|-+$/g, "");
  return (cleaned || "e2e").slice(0, 20);
}

export interface TestOrganisation {
  slug: string;
  name: string;
}

export interface TestUser {
  email: string;
  password: string;
  fullName: string;
}

export function newOrganisation(label = "e2e"): TestOrganisation {
  const slug = `${safeLabel(label)}-${hex(5)}`;
  return { slug, name: `E2E ${slug}` };
}

export function newUser(label = "user"): TestUser {
  const tag = safeLabel(label);
  return {
    email: `${tag}-${hex(5)}@example.test`,
    password: `e2e ${hex(12)} passphrase`,
    fullName: `E2E ${tag}`,
  };
}
