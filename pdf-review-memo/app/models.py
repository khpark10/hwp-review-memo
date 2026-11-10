from dataclasses import asdict, dataclass, field


@dataclass
class ReviewDocument:
    lines: list[str]
    source_kind: str
    warnings: list[str] = field(default_factory=list)
    tables: list[dict] = field(default_factory=list)
    numeric_audit: dict = field(default_factory=dict)


@dataclass
class Finding:
    id: str
    kind: str
    line: int
    quote: str
    comment: str
    source: str
    confidence: str = '높음'
    evidence: str = ''
    page: int | None = None
    rects: list[list[float]] = field(default_factory=list)
    location_status: str = 'unlocated'
    output_page: int | None = None
    verification: str = 'model_review'
    cell_ids: list[str] = field(default_factory=list)
    relation_id: str = ''
    context_judgment: str = ''

    def dict(self):
        return asdict(self)
