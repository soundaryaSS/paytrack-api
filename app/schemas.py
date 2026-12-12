from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field


class UserCreate(BaseModel):
    email: EmailStr
    password: str = Field(min_length=6)


class UserOut(BaseModel):
    id: int
    email: EmailStr

    model_config = ConfigDict(from_attributes=True)


class WalletOut(BaseModel):
    id: int
    balance: Decimal
    currency: str

    model_config = ConfigDict(from_attributes=True)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"

class DepositIn(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)


class TransferIn(BaseModel):
    to_user_id: int
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    category: str = Field(default="transfer", min_length=1, max_length=50)


class TransactionOut(BaseModel):
    id: int
    from_wallet_id: int | None
    to_wallet_id: int
    amount: Decimal
    category: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)

class ExportCreate(BaseModel):
    callback_url: str | None = Field(default=None, max_length=500)


class ExportJobOut(BaseModel):
    id: int
    status: str
    callback_url: str | None
    file_path: str | None
    row_count: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)