"""
User schemas (Pydantic v2).

Note: we keep request models (what the client sends) separate from
response models (what we send back). Password hashes never appear in
any response model - they simply aren't a field on UserPublic.
"""

from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, BaseModel, EmailStr, Field


def _fits_bcrypt(password: str) -> str:
    if len(password.encode("utf-8")) > 72:
        raise ValueError(
            "Password is too long. Use at most 72 bytes: 72 plain letters, "
            "fewer with accents or other scripts."
        )
    return password


# For a password being set. bcrypt raises above 72 bytes.
NewPassword = Annotated[
    str, Field(min_length=8, max_length=128), AfterValidator(_fits_bcrypt)
]


class UserRegister(BaseModel):
    name: str = Field(..., min_length=2, max_length=80)
    email: EmailStr
    password: NewPassword
    timezone: str = Field("", max_length=64)  # the browser's; a wrong one is ignored


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class UserPublic(BaseModel):
    id: str
    name: str
    email: EmailStr
    created_at: datetime
    isAdmin: bool = False
    adminBasePath: str | None = None  # only sent to admins
    mfaEnabled: bool = False
    mfaRequired: bool = False  # admins must have it
    usage: dict | None = None  # full usage for admin self-view

    class Config:
        extra = "allow"  # allow additional fields from backend


class Token(BaseModel):
    access_token: str = ""
    mfa_required: bool = (
        False  # password was right; send the code with mfa_token to /auth/mfa/verify
    )
    mfa_token: str | None = None
    token_type: str = "bearer"


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=10)
    new_password: NewPassword


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: NewPassword


class DataResetRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)
    confirm: str = Field(..., max_length=20)


class DeleteAccountRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=128)


class MessageResponse(BaseModel):
    message: str
