"""Request bodies and their validation."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, field_validator, model_validator

from accounting.register import MAX_MATCHING_IDS

AccountType = Literal["chequing", "savings", "credit_card", "cash", "other"]
Currency = Literal["CAD", "USD", "EUR", "GBP", "AUD", "NZD", "JPY"]


class PreviewRequest(BaseModel):
    selected_folder: str = Field(min_length=1, max_length=32767)


class ScanRequest(BaseModel):
    selected_folder: str = Field(min_length=1, max_length=32767)
    # From the preview the user confirmed; the folder and its files must still match it.
    preview_token: str = Field(pattern="^[0-9a-f]{64}$")


def _valid_name(value: str) -> str:
    cleaned = " ".join(value.split())
    if not 1 <= len(cleaned) <= 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError("Enter an account name of 1 to 80 characters.")
    return cleaned


def _valid_account_number(value: str | None) -> str | None:
    """As printed on statements: 4-40 characters of letters, digits, spaces, dashes and * (masked digits), with at least 4 digits."""
    if value is None:
        return None
    cleaned = " ".join(value.split())
    if not (4 <= len(cleaned) <= 40 and all(ch.isascii() and (ch.isalnum() or ch in " -*") for ch in value)
            and sum(ch.isdigit() for ch in cleaned) >= 4):
        raise ValueError("Enter the account number as printed on statements: 4 to 40 letters, digits, spaces or dashes, "
                         "with at least 4 digits.")
    return cleaned


class AccountCreate(BaseModel):
    # Unknown fields (scope_id, is_active, legacy identifiers, ...) are rejected, not ignored.
    model_config = ConfigDict(extra="forbid")
    name: str
    account_type: AccountType
    currency: Currency
    account_number: str | None = None

    _name = field_validator("name")(_valid_name)
    _number = field_validator("account_number")(_valid_account_number)


class TransactionCategoryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_id: str = Field(min_length=1, max_length=100)
    category_id: str | None = Field(max_length=100)


class TransactionCategorySave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    changes: list[TransactionCategoryChange] = Field(min_length=1, max_length=MAX_MATCHING_IDS)
    remember: StrictBool = False
    apply_to_uncategorized: StrictBool = False


class TransactionEdit(BaseModel):
    """Any of: corrected values, the review flag and its note, business or personal use. Omitted fields stay as they are."""

    model_config = ConfigDict(extra="forbid")
    transaction_date: str | None = Field(default=None, max_length=10)
    description: str | None = Field(default=None, max_length=500)
    amount_minor: StrictInt | None = Field(default=None, gt=0)
    direction: Literal["debit", "credit"] | None = None
    flagged: StrictBool | None = None
    flag_note: str | None = Field(default=None, max_length=500)
    use_type: Literal["business", "personal"] | None = None


class TransactionIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    transaction_ids: list[str] = Field(min_length=1, max_length=MAX_MATCHING_IDS)


class RulesTidy(BaseModel):
    model_config = ConfigDict(extra="forbid")
    finding_ids: list[str] = Field(min_length=1, max_length=1000)


class AiRun(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=1, max_length=200)


class AiSuggestionIds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suggestion_ids: list[str] = Field(min_length=1, max_length=1000)


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    match_text: str = Field(min_length=1, max_length=200)
    category_id: str = Field(min_length=1, max_length=100)


class RuleUpdate(BaseModel):
    """A new category, a new merchant name, or both."""
    model_config = ConfigDict(extra="forbid")
    category_id: str | None = Field(default=None, min_length=1, max_length=100)
    match_text: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _something(self):
        if self.category_id is None and self.match_text is None:
            raise ValueError("Give a category or a merchant name.")
        return self


class MerchantEntrySave(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant: str = Field(min_length=1, max_length=100)
    category_id: str = Field(min_length=1, max_length=100)


class MerchantEntryRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant: str = Field(min_length=1, max_length=100)


class MerchantListUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class MerchantEntryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    merchant_key: str = Field(min_length=1, max_length=100)
    excluded: StrictBool


class SettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    default_currency: Currency | None



def _valid_category_name(value: str) -> str:
    try:
        return _valid_name(value)
    except ValueError:
        raise ValueError("Enter a category name of 1 to 80 characters.") from None


class CategoryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str

    _name = field_validator("name")(_valid_category_name)


def _valid_tax_name(value: str) -> str:
    try:
        return _valid_name(value)
    except ValueError:
        raise ValueError("Enter a tax category name of 1 to 80 characters.") from None


class RegisterExport(BaseModel):
    """A file path the user chose in the save dialog, and the selection to export."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=32767)
    date_from: str | None = None
    date_to: str | None = None
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class TransferPair(BaseModel):
    """A posted withdrawal (money out) and a posted deposit (money in) in the same scope."""

    model_config = ConfigDict(extra="forbid")
    out_transaction_id: str = Field(min_length=1, max_length=64)
    in_transaction_id: str = Field(min_length=1, max_length=64)

    @model_validator(mode="after")
    def _two_transactions(self):
        if self.out_transaction_id == self.in_transaction_id:
            raise ValueError("A transfer needs two different transactions.")
        return self


class TaxCategoryCreate(BaseModel):
    """``included`` needs a rate in basis points (1300 = 13.00%); ``zero_rated`` and ``exempt`` must not have one."""

    model_config = ConfigDict(extra="forbid")
    name: str
    treatment: Literal["included", "zero_rated", "exempt"]
    rate_bp: StrictInt | None = Field(default=None, ge=1, le=5000)

    _name = field_validator("name")(_valid_tax_name)

    @model_validator(mode="after")
    def _rate_matches_treatment(self):
        if (self.treatment == "included") != (self.rate_bp is not None):
            raise ValueError("HST included needs a rate; zero-rated and exempt have none.")
        return self


class TaxCategoryRename(BaseModel):
    model_config = ConfigDict(extra="forbid")  # treatment and rate cannot be changed
    name: str

    _name = field_validator("name")(_valid_tax_name)


class AccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    account_type: AccountType | None = None
    currency: Currency | None = None
    # null clears the number; omitted leaves it unchanged
    account_number: str | None = None

    _name = field_validator("name")(lambda value: value if value is None else _valid_name(value))
    _number = field_validator("account_number")(_valid_account_number)

    def changes(self) -> dict:
        changes = self.model_dump(exclude_none=True)
        if "account_number" in self.model_fields_set:
            changes["account_number"] = self.account_number
        if not changes:
            raise ValueError("Nothing to change.")
        return changes


def _valid_iso_date(value: str | None) -> str | None:
    from datetime import date

    if value is None:
        return None
    try:
        if len(value) != 10 or date.fromisoformat(value).isoformat() != value:
            raise ValueError
    except ValueError:
        raise ValueError("Enter the date as YYYY-MM-DD.") from None
    return value


def _valid_description(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.split())
    if not 1 <= len(cleaned) <= 500 or any(ord(ch) < 32 and ch not in "\t\n\r" for ch in value):
        raise ValueError("Enter a description of 1 to 500 characters.")
    return cleaned


class ReviewUpdate(BaseModel):
    """Changes to one staged row's review. Omitted fields are unchanged; null clears a correction."""

    model_config = ConfigDict(extra="forbid")
    account_id: str | None = Field(default=None, min_length=1, max_length=100)
    category_id: str | None = Field(default=None, min_length=1, max_length=100)
    tax_category_id: str | None = Field(default=None, min_length=1, max_length=100)
    # Also save an exact vendor rule: this description -> this category (within the row's scope).
    remember_category: StrictBool = False
    transaction_date: str | None = None
    description: str | None = None
    direction: Literal["debit", "credit"] | None = None
    amount_minor: StrictInt | None = Field(default=None, gt=0, le=10**13)
    currency: Currency | None = None
    overlap_confirmed: StrictBool = False
    cross_scope_confirmed: StrictBool = False
    excluded: StrictBool = False

    _date = field_validator("transaction_date")(_valid_iso_date)
    _description = field_validator("description")(_valid_description)

    def changes(self) -> dict:
        if not self.model_fields_set:
            raise ValueError("Nothing to change.")
        return {name: getattr(self, name) for name in self.model_fields_set}


class FileAccountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account_id: str = Field(min_length=1, max_length=100)


class BulkRecordReview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    record_ids: list[str] = Field(min_length=1, max_length=200)
    excluded: StrictBool = True
