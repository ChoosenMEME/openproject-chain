"""External service clients (OpenProject MCP/REST, LLM factory, seeding)."""

from openproject_chain.clients.llm_factory import (
    create_chat_model,
    create_openai_client,
    create_structured_chat_model,
)
from openproject_chain.clients.openproject_mcp import (
    AuthScheme,
    MCPTransport,
    OpenProjectMCPClient,
    build_openproject_auth_headers,
)
from openproject_chain.clients.openproject_rest import OpenProjectRESTClient
from openproject_chain.clients.seeding import (
    STAGE_1_COMMENTS,
    STAGE_1_WORK_PACKAGES,
    STAGE_2_ESCALATION_COMMENT,
    SeedResult,
    build_work_package_schedule,
    reset_project,
    seed_stage_1,
    seed_stage_2,
)

__all__ = [
    "AuthScheme",
    "MCPTransport",
    "OpenProjectMCPClient",
    "OpenProjectRESTClient",
    "STAGE_1_COMMENTS",
    "STAGE_1_WORK_PACKAGES",
    "STAGE_2_ESCALATION_COMMENT",
    "SeedResult",
    "build_openproject_auth_headers",
    "build_work_package_schedule",
    "create_chat_model",
    "create_openai_client",
    "create_structured_chat_model",
    "reset_project",
    "seed_stage_1",
    "seed_stage_2",
]
