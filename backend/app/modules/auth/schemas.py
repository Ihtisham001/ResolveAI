"""Request/response bodies for the auth endpoints. Unknown fields are rejected (extra="forbid").

Validation errors never echo input values (app.core.errors). Password *policy* is checked by the
service with a specific message; the schemas only bound sizes.
"""

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$"
    ),
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Slug = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9-]{3,40}$")
]
# Generous upper bound on the request; the policy and hasher enforce 1024 bytes.
Password = Annotated[str, StringConstraints(min_length=1, max_length=4096)]


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class OrganizationSignupRequest(_Request):
    organization_name: Name
    organization_slug: Slug
    full_name: Name
    email: Email
    password: Password


class CustomerRegistrationRequest(_Request):
    org_slug: Slug
    email: Email
    password: Password
    full_name: Name


class LoginRequest(_Request):
    # Lenient on purpose: a malformed slug or email gets the same 401 as a wrong password.
    org_slug: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    email: Annotated[str, StringConstraints(min_length=1, max_length=320)]
    password: Password


class TokenResponse(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105  (OAuth token type, not a secret)
    expires_in: int = Field(description="Seconds until the access token expires")
    user_id: uuid.UUID
    organization_id: uuid.UUID


class MeUser(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: str


class MeOrganization(BaseModel):
    id: uuid.UUID
    slug: str
    name: str


class MeResponse(BaseModel):
    user: MeUser
    organization: MeOrganization
    permissions: list[str]
    session_id: uuid.UUID
