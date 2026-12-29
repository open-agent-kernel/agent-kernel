import logging
from typing import Any

import logfire
from opentelemetry import trace

from ...core import Agent as BaseAgent
from ...core import Session
from ...core.model import AgentReply, AgentRequest
from ...framework.pydanticai.pydanticai import PydanticAIRealtimeRunner, PydanticAIRunner
from ..base import RealtimeCallSpan, TracedRealtimeRunner
from ..otel import OTelRealtimeCallSpan


class LogfirePydanticAIRunner(PydanticAIRunner):

    def __init__(self):
        """
        Initializes a LogfirePydanticAIRunner instance.
        """
        super().__init__()
        self._log = logging.getLogger("ak.trace.logfire.pydanticai")

        logfire.instrument_pydantic_ai()

    async def run(self, agent: Any, session: Session, requests: list[AgentRequest]) -> AgentReply:
        """
        Runs the Pydantic AI agent with provided multi modal inputs.
        :param agent: The Pydantic AI agent to run.
        :param session: The session to use for the agent.
        :param requests: The requests to the agent.
        :return: The result of the agent's execution.
        """
        with logfire.span("Agent Kernel Pydantic AI", session_id=session.id) as span:
            result = await super().run(agent, session, requests)
            span.set_attribute("input", result.prompt)
            span.set_attribute("output", str(result))
        return result


class LogfirePydanticAIRealtimeRunner(TracedRealtimeRunner, PydanticAIRealtimeRunner):
    """
    The Pydantic AI realtime runner with one Logfire span over each call, tagged with the session id as this provider's ``run()`` span is.
    """

    SPAN_NAME = "Agent Kernel Pydantic AI realtime"

    def _start_call_span(self, session: Session, agent: BaseAgent) -> RealtimeCallSpan:
        return OTelRealtimeCallSpan(trace.get_tracer("agentkernel.trace.logfire"), self.SPAN_NAME, {"session_id": session.id})
