from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class Field_(BaseModel, Generic[T]):
    """A single extracted value with the exact source text it came from."""

    model_config = ConfigDict(extra="forbid")

    value: T
    span: str
    page: int = Field(ge=1)
    confidence: float = Field(ge=0.0, le=1.0)


class MsmeRequirement(StrEnum):
    required = "required"
    preferred = "preferred"
    none = "none"
    unstated = "unstated"


class BiddingType(StrEnum):
    l1 = "l1"
    qcbs = "qcbs"
    reverse_auction = "reverse_auction"
    unstated = "unstated"


class TurnoverRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_inr: Decimal | None = None
    years: int | None = None
    period_label: str | None = None


class ExperienceRequirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    years: int | None = None
    similar_work_description: str | None = None


class OemAuthorisation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    required: bool
    scope: str | None = None


class RequiredDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    mandatory: bool = True
    format_hint: str | None = None


class PenaltyClause(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    category: str
    severity: str


class TenderExtraction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tender_ref: Field_[str] | None = None
    title: Field_[str]
    department: Field_[str] | None = None
    bid_end_datetime: Field_[datetime]
    bid_opening_datetime: Field_[datetime] | None = None
    tender_value_inr: Field_[Decimal] | None = None
    # "Not specified" is a legitimate answer on Indian tenders; null must stay legal.
    emd_amount_inr: Field_[Decimal] | None = None
    emd_exemptions: list[str] = Field(default_factory=list)
    turnover_requirement: TurnoverRequirement = TurnoverRequirement()
    experience_requirement: ExperienceRequirement = ExperienceRequirement()
    msme_requirement: MsmeRequirement = MsmeRequirement.unstated
    oem_authorisation: OemAuthorisation | None = None
    required_documents: list[RequiredDoc] = Field(default_factory=list)
    state_restriction: list[str] = Field(default_factory=list)
    penalty_clauses: list[PenaltyClause] = Field(default_factory=list)
    delivery_days: int | None = None
    bidding_type: BiddingType = BiddingType.unstated

# wire names for the schema doc / prompt
TOP_LEVEL_FIELDS = tuple(TenderExtraction.model_fields)
