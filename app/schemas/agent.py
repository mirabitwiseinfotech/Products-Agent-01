"""HTTP request schemas for the commerce readiness agent."""

from pydantic import BaseModel, Field


class ProposalRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=200)


class ProposalActionRequest(BaseModel):
    task_id: str = Field(min_length=24, max_length=24)
    product_id: str = Field(min_length=1, max_length=200)
    proposal_version: int = Field(ge=1)
    approved_fields: dict


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    conversation_id: str | None = None


class AgentMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    conversation_id: str | None = None


class AgentConfirmationRequest(BaseModel):
    task_id: str = Field(min_length=24, max_length=24)
    approved: bool


class ResearchTestRequest(BaseModel):
    product_id: str = Field(min_length=1)
