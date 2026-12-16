"""HTTP request schemas for the commerce readiness agent."""

from typing import Literal

from pydantic import BaseModel, Field, model_validator


class ProposalRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=200)


class ProposalActionRequest(BaseModel):
    task_id: str | None = Field(default=None, max_length=100)
    product_id: str = Field(min_length=1, max_length=200)
    proposal_version: int = Field(ge=1)
    approved_fields: dict
    confirm_identity_change: bool = False


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    conversation_id: str | None = None
    scope: str | None = None
    product_ids: list[str] | None = None
    target_fields: list[str] | None = None


class AgentMessageRequest(BaseModel):
    message: str = Field(min_length=1, max_length=5000)
    conversation_id: str | None = None
    scope: str | None = None
    product_ids: list[str] | None = None
    target_fields: list[str] | None = None
    seo_mode: Literal["standard", "trending"] | None = None
    replace_proposal_id: str | None = None


class AgentConfirmationRequest(BaseModel):
    task_id: str | None = None
    approved: bool
    proposal_id: str | None = None
    proposal_ids: list[str] | None = None
    proposal_version: int | None = None
    conversation_id: str | None = None
    confirm_identity_change: bool = False

    @model_validator(mode="after")
    def validate_task_or_proposal(self):
        t_id = self.task_id.strip() if isinstance(self.task_id, str) else None
        p_id = self.proposal_id.strip() if isinstance(self.proposal_id, str) else None
        p_ids = [pid.strip() for pid in self.proposal_ids if isinstance(pid, str) and pid.strip()] if self.proposal_ids else []

        if not t_id and not p_id and not p_ids:
            raise ValueError("Either task_id, proposal_id, or proposal_ids must be provided.")

        if t_id and not p_id and not p_ids and t_id != "all":
            if len(t_id) < 8:
                raise ValueError("task_id must be at least 8 characters long.")

        return self


class AgentNextBatchRequest(BaseModel):
    task_id: str | None = None
    job_id: str | None = None
    conversation_id: str | None = None
    seo_mode: Literal["standard", "trending"] | None = None

    @model_validator(mode="after")
    def validate_task_or_job(self):
        t_id = self.task_id.strip() if isinstance(self.task_id, str) else None
        j_id = self.job_id.strip() if isinstance(self.job_id, str) else None
        if not t_id and not j_id:
            raise ValueError("Either task_id or job_id must be provided.")
        return self


class ResearchTestRequest(BaseModel):
    product_id: str = Field(min_length=1)
