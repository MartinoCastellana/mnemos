from datetime import datetime
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PipelineMode = Literal["STANDARD", "MULTI_AGENT", "AUTO", "OCR_ONLY"]


class FieldDefinitionIn(BaseModel):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]{1,79}$")
    label: str = Field(min_length=1, max_length=160)
    instructions: str
    positive_examples: list[str] = []
    negative_examples: list[str] = []
    validator: dict[str, Any] = {}
    ranking_rules: list[dict[str, Any]] = []
    strategy: dict[str, Any] = {}
    enabled: bool = True

    @model_validator(mode="after")
    def validate_configuration(self):
        self.label = self.label.strip()
        if not self.label:
            raise ValueError("Il nome visibile del campo è obbligatorio")
        for name in ("keywords", "allowed_roles"):
            values = self.strategy.get(name, [])
            if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
                raise ValueError(f"{self.label}: {name} deve essere una lista di testi")
            if name in self.strategy:
                self.strategy[name] = [item.strip() for item in values if item.strip()]
        for pattern, extraction in (
            (self.strategy.get("pattern"), True),
            (self.validator.get("value_pattern"), False),
        ):
            if not pattern:
                continue
            if not isinstance(pattern, str):
                raise ValueError(f"{self.label}: il pattern deve essere un testo")
            try:
                compiled = re.compile(pattern, re.IGNORECASE)
            except re.error as exc:
                raise ValueError(f"Pattern non valido per {self.label}: {exc}") from exc
            if extraction and "value" not in compiled.groupindex:
                raise ValueError(f"Il pattern di {self.label} deve includere (?P<value>...)")
        return self


class FieldDefinitionOut(FieldDefinitionIn):
    id: int
    model_config = ConfigDict(from_attributes=True)


class FieldResultOut(BaseModel):
    field_key: str
    value: str | None
    confidence: float
    page_number: int | None
    bbox: list[float] | None
    evidence: str
    reasoning: list[str]
    validated_by: str
    candidates: list[dict[str, Any]]
    model_config = ConfigDict(from_attributes=True)


class PageOut(BaseModel):
    page_number: int
    text: str = ""
    summary: str
    anchors: dict[str, Any]
    cluster_label: str
    render_url: str | None = None
    model_config = ConfigDict(from_attributes=True)


class AuditOut(BaseModel):
    id: int
    stage: str
    agent: str
    action: str
    detail: dict[str, Any]
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class DocumentOut(BaseModel):
    id: str
    filename: str
    page_count: int
    status: str
    pipeline_mode: str
    error: str | None
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class DocumentDetail(DocumentOut):
    pages: list[PageOut]
    results: list[FieldResultOut]
    audits: list[AuditOut]


class ProcessRequest(BaseModel):
    mode: PipelineMode = "AUTO"


class FieldValueUpdate(BaseModel):
    value: str | None = Field(default=None, max_length=10000)
    selected_candidate_id: int | None = None
