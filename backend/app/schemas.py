"""Request and response models of the HTTP API."""
from typing import Literal

from pydantic import BaseModel, Field

Report = Literal["SYR", "WGI", "WGII", "WGIII"]
Kind = Literal["text", "figure", "table"]


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    reports: list[Report] | None = None
    kind: Kind | None = None
    k: int = Field(default=10, ge=1, le=50)


class Passage(BaseModel):
    chunk_id: str
    report: str
    kind: str
    context: str | None = None
    page_printed: str | None = None
    text: str
    score: float | None = None
    section_id: str | None = None
    figure_id: str | None = None
    table_id: str | None = None


class SearchResponse(BaseModel):
    passages: list[Passage]


class AskRequest(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    no_cache: bool = False                     # skip all four cache layers (needs the X-Admin-Token header)


class AskResponse(BaseModel):
    answer: str
    sources: list[Passage]
    figures: list["Figure"] = []               # figures the agent opened, shown below the answer
    tool_calls: list[dict]
    usage: dict
    verified: bool | None = None               # every shown answer passed the citation check
    checks: dict = {}                          # {"citations": n, "supported": k, "unsupported": [...]}
    notices: list[str] = []                    # e.g. personal data removed from the question
    blocked: Literal["off_topic", "unverified"] | None = None
    cache: Literal["exact", "semantic"] | None = None
    cached_question: str | None = None         # not exposed: another visitor's question
    similarity: float | None = None


class Figure(BaseModel):
    figure_id: str
    report: str | None = None
    label: str | None = None
    caption: str | None = None
    page_printed: str | None = None
    figure_type: str | None = None
    description: str | None = None
    key_findings: list[str] | None = None
    scenarios: list[str] | None = None
    regions: list[str] | None = None
    images: list[str] = []                    # URLs of the figure's images


AskResponse.model_rebuild()
