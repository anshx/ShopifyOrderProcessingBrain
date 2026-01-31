from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class PageType(str, Enum):
    """Page type for browser detection."""
    ORDER_CONTENT = "order_content"
    INTERSTITIAL = "interstitial"
    OTHER = "other"


class OrderMetadata(BaseModel):
    """Lightweight order metadata for diversity analysis."""
    id: str
    order_number: str
    tags: List[str] = Field(default_factory=list)
    financial_status: str
    fulfillment_status: Optional[str] = None
    created_at: datetime
    fulfilled_at: Optional[datetime] = None
    payment_gateway_names: List[str] = Field(default_factory=list)
    note_attribute_keys: List[str] = Field(default_factory=list)


class OrderPattern(BaseModel):
    """Pattern detected in orders of a specific type."""
    payment_type: Literal["prepaid", "cod", "partial_paid"]
    common_tags: List[str] = Field(default_factory=list)
    avg_fulfillment_time_hours: Optional[float] = None
    has_address_modifications: bool = False
    note_attribute_keys: List[str] = Field(default_factory=list)
    fulfillment_methods: List[str] = Field(default_factory=list)
    sample_order_count: int = 0


class InstalledApp(BaseModel):
    """Installed Shopify app information."""
    name: str
    handle: Optional[str] = None
    category: Optional[str] = None  # fulfillment, verification, communication
    detected_tags: List[str] = Field(default_factory=list)
    description: Optional[str] = None
    permissions: List[str] = Field(default_factory=list)


class FulfillmentSource(BaseModel):
    """Information about who/what fulfilled an order."""
    order_id: str
    fulfillment_id: str
    fulfilled_at: datetime
    source: str  # "manual", "api", "app"
    source_app_name: Optional[str] = None
    fulfillment_service: Optional[str] = None
    tracking_company: Optional[str] = None
    tracking_number: Optional[str] = None


class LLMInferredInsight(BaseModel):
    """Insight inferred by LLM from order data."""
    insight_type: str  # "tag_meaning", "app_correlation", "workflow_step"
    description: str
    evidence: List[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    related_app: Optional[str] = None
    affects_order_types: List[str] = Field(default_factory=list)  # ["cod", "prepaid", "all"]


class DiversityReport(BaseModel):
    """Report on order diversity for sampling."""
    all_tags: Dict[str, int] = Field(default_factory=dict)
    all_note_keys: Dict[str, List[str]] = Field(default_factory=dict)
    fulfillment_methods: Dict[str, int] = Field(default_factory=dict)
    timing_buckets: Dict[str, int] = Field(default_factory=dict)
    recommended_prepaid_ids: List[str] = Field(default_factory=list)
    recommended_cod_ids: List[str] = Field(default_factory=list)
    recommended_partial_paid_ids: List[str] = Field(default_factory=list)


class IntelReport(BaseModel):
    """Complete intelligence report from API analysis."""
    store_url: str
    collected_at: datetime = Field(default_factory=datetime.now)
    total_orders_analyzed: int = 0
    prepaid_patterns: Optional[OrderPattern] = None
    cod_patterns: Optional[OrderPattern] = None
    partial_paid_patterns: Optional[OrderPattern] = None
    installed_apps: List[InstalledApp] = Field(default_factory=list)
    detected_workflows: List[str] = Field(default_factory=list)
    llm_insights: List[LLMInferredInsight] = Field(default_factory=list)
    questions_for_merchant: List[str] = Field(default_factory=list)
    diversity_report: Optional[DiversityReport] = None
    raw_orders_sample: Dict[str, List[Dict[str, Any]]] = Field(default_factory=dict)
    fulfillment_patterns: Dict[str, Any] = Field(default_factory=dict)  # Who fulfilled, apps used, timing


class NetworkRequest(BaseModel):
    """Captured network request from browser."""
    url: str
    method: str
    request_headers: Dict[str, str] = Field(default_factory=dict)
    request_body: Optional[str] = None
    response_status: int = 0
    response_body: Optional[str] = None
    timestamp: datetime = Field(default_factory=datetime.now)
    triggered_by: Optional[str] = None


class ActionButton(BaseModel):
    """Detected action button on a page."""
    selector: str
    text: str
    likely_purpose: str  # "confirmation", "shipping", "risk"
    associated_app: Optional[str] = None
    aria_label: Optional[str] = None
    title: Optional[str] = None


class ActionFlow(BaseModel):
    """Flow of actions triggered by a button click."""
    action_name: str
    button_selector: str
    button_text: str
    api_calls_triggered: List[NetworkRequest] = Field(default_factory=list)
    result: Optional[str] = None


class ThirdPartyAPICall(BaseModel):
    """Detected third-party API call."""
    app_name: str
    endpoint: str
    purpose: str
    data_sent: Dict[str, Any] = Field(default_factory=dict)


class BrowserSummaryForLLM(BaseModel):
    """Minimal, structured browser data for LLM analysis."""
    external_services_detected: List[Dict[str, str]] = Field(default_factory=list)
    action_buttons_found: List[Dict[str, str]] = Field(default_factory=list)
    patterns_detected: List[str] = Field(default_factory=list)


class BrowserQAContext(BaseModel):
    """Packaged browser findings for Q&A agent."""
    detected_buttons: List[ActionButton] = Field(default_factory=list)
    passive_network_calls: List[NetworkRequest] = Field(default_factory=list)
    third_party_services_detected: List[str] = Field(default_factory=list)
    suggested_questions: List[str] = Field(default_factory=list)
    screenshots: List[str] = Field(default_factory=list)
    summary_for_llm: Optional[BrowserSummaryForLLM] = None


class QuestionOption(BaseModel):
    """Option for a multiple-choice question."""
    id: str
    label: str
    description: str
    implies: List[str] = Field(default_factory=list)


class IntelligentQuestion(BaseModel):
    """LLM-generated question for merchant."""
    id: str
    context: str
    question: str
    options: List[QuestionOption]
    allow_multiple: bool = False
    follow_up_logic: Dict[str, str] = Field(default_factory=dict)


class QuestionResponse(BaseModel):
    """Merchant's response to a question."""
    question_id: str
    selected_option_ids: List[str]
    custom_text: Optional[str] = None


class WorkflowStep(BaseModel):
    """Single step in a workflow."""
    step_number: int
    action: str
    actor: str  # "system", "app:shiprocket", "manual", etc.
    condition: Optional[str] = None
    duration_hint: Optional[str] = None


class MerchantWorkflow(BaseModel):
    """Complete workflow model for an order type."""
    order_type: str  # "prepaid", "cod", "partial_paid"
    steps: List[WorkflowStep] = Field(default_factory=list)
    apps_involved: List[str] = Field(default_factory=list)
    manual_actions: List[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0, default=0.5)

    def to_markdown(self) -> str:
        """Convert workflow to markdown format."""
        lines = [f"## {self.order_type.upper()} ORDERS\n"]
        for step in self.steps:
            condition = f" (if {step.condition})" if step.condition else ""
            duration = f" [{step.duration_hint}]" if step.duration_hint else ""
            lines.append(f"{step.step_number}. {step.action}{condition}{duration}")
            lines.append(f"   Actor: {step.actor}")

        if self.apps_involved:
            lines.append(f"\nApps: {', '.join(self.apps_involved)}")
        if self.manual_actions:
            lines.append(f"Manual actions: {', '.join(self.manual_actions)}")

        return "\n".join(lines)
