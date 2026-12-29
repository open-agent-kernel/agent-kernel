import logging
from typing import Any, ClassVar

from langfuse import Langfuse, get_client, propagate_attributes
from openinference.instrumentation.pydantic_ai import OpenInferenceSpanProcessor
from opentelemetry import trace as trace_api
from pydantic_ai import Agent

from ...core import Agent as BaseAgent
from ...core import Session
from ...core.model import AgentReply, AgentRequest
from ...framework.pydanticai.pydanticai import PydanticAIRealtimeRunner, PydanticAIRunner
from ..base import RealtimeCallSpan, TracedRealtimeRunner
from .langfuse import LangFuse, LangFuseRealtimeCallSpan


class LangFusePydanticAIRunner(PydanticAIRunner):

    _instrumented_provider: ClassVar[Any] = None

    def __init__(self, client: Langfuse):
        """
        Initializes a LangFusePydanticAIRunner instance.
        :param client: The Langfuse client instance.
        """
        super().__init__()
        self._client = client
        self._log = logging.getLogger("ak.trace.langfuse.pydanticai")

        self.instrument()

    @classmethod
    def instrument(cls) -> None:
        """
        Turns on Pydantic AI's own spans and the OpenInference processor that translates them, the processor once per
        tracer provider: the text runner and the realtime method both call this.
        """
        Agent.instrument_all()
        tracer_provider = trace_api.get_tracer_provider()
        if tracer_provider is LangFusePydanticAIRunner._instrumented_provider:
            return
        if hasattr(tracer_provider, "add_span_processor"):
            tracer_provider.add_span_processor(OpenInferenceSpanProcessor())
            LangFusePydanticAIRunner._instrumented_provider = tracer_provider
        else:
            logging.getLogger("ak.trace.langfuse.pydanticai").debug(
                "Active TracerProvider does not support add_span_processor; skipping OpenInference span processor"
            )

    async def run(self, agent: Any, session: Session, requests: list[AgentRequest]) -> AgentReply:
        """
        Runs the Pydantic AI agent with provided multi modal inputs.
        :param agent: The Pydantic AI agent to run.
        :param session: The session to use for the agent.
        :param requests: The requests to the agent.
        :return: The result of the agent's execution.
        """

        try:
            with propagate_attributes(session_id=session.id, tags=["agentkernel"]):

                with self._client.start_as_current_observation(name="Agent Kernel Pydantic AI", as_type="span") as span:

                    result = await super().run(agent, session, requests)
                    span.update(input=result.prompt, output=str(result))
        finally:
            LangFuse.flush_on_lambda(self._client)

        return result


class LangFusePydanticAIRealtimeRunner(TracedRealtimeRunner, PydanticAIRealtimeRunner):
    """
    The Pydantic AI realtime runner with one LangFuse span over each call, tagged with the session id as this provider's ``run()`` span is.
    """

    SPAN_NAME = "Agent Kernel Pydantic AI realtime"

    def _start_call_span(self, session: Session, agent: BaseAgent) -> RealtimeCallSpan:
        return LangFuseRealtimeCallSpan(get_client(), self.SPAN_NAME, session.id)
