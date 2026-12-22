"""Input and public response models for accounts."""

from typing import Literal
from unicodedata import normalize
from uuid import UUID

from email_validator import validate_email
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    email: str = Field(max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def canonical_email(cls, value: str) -> str:
        email = validate_email(
            value.strip(), allow_smtputf8=False, check_deliverability=False
        )
        if not email.ascii_email:
            raise ValueError("Unsupported email address")
        return email.ascii_email.lower()

    @field_validator("password")
    @classmethod
    def normalize_password(cls, value: SecretStr) -> SecretStr:
        password = normalize("NFC", value.get_secret_value())
        if len(password) > 128:
            raise ValueError("Password is too long")
        return SecretStr(password)


class Registration(Credentials):
    password: SecretStr = Field(min_length=15, max_length=128)

    @field_validator("password")
    @classmethod
    def check_password(cls, value: SecretStr) -> SecretStr:
        password = value.get_secret_value()
        if len(password) < 15 or password.isspace():
            raise ValueError("Use a passphrase of at least 15 characters")
        return value


class Account(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)
    id: UUID
    email: str
    role: Literal["USER", "ADMIN"]


class AccessToken(BaseModel):
    access_token: str = Field(repr=False)
    token_type: Literal["bearer"] = "bearer"
    expires_in: int


class InventorySummary(BaseModel):
    total_seats: int
    enabled_seats: int
