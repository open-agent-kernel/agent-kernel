import logging
from typing import Any

from pydantic_ai import Agent

from ...core import Agent as BaseAgent
from ...core import Session
from ...core.model import AgentReply, AgentRequest
from ...framework.pydanticai.pydanticai import PydanticAIRealtimeRunner, PydanticAIRunner
from ..base import RealtimeCallSpan, TracedRealtimeRunner
from .openllmetry import OpenLLMetryRealtimeCallSpan, TraceloopContext


class OpenLLMetryPydanticAIRunner(PydanticAIRunner):

    def __init__(self):
        """
        Initializes an OpenLLMetryPydanticAIRunner instance.
        """
        super().__init__()
        self._log = logging.getLogger("ak.trace.openllmetry.pydanticai")

        Agent.instrument_all()

    async def run(self, agent: Any, session: Session, requests: list[AgentRequest]) -> AgentReply:
        """
        Runs the Pydantic AI agent with provided multi modal inputs.
        :param agent: The Pydantic AI agent to run.
        :param session: The session to use for the agent.
        :param requests: The requests to the agent.
        :return: The result of the agent's execution.
        """

        with TraceloopContext(app_name="AgentKernel Pydantic AI", association_properties={"session_id": session.id}):
            result = await super().run(agent, session, requests)
        return result


class OpenLLMetryPydanticAIRealtimeRunner(TracedRealtimeRunner, PydanticAIRealtimeRunner):
    """
    The Pydantic AI realtime runner with one OpenLLMetry span over each call, tagged with the session id as this provider's ``run()`` span is.
    """

    SPAN_NAME = "Agent Kernel Pydantic AI realtime"

    def _start_call_span(self, session: Session, agent: BaseAgent) -> RealtimeCallSpan:
        return OpenLLMetryRealtimeCallSpan(self.SPAN_NAME, session.id)
