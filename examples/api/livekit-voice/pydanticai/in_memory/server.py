import logging
import os

from agentkernel.framework.pydanticai import PydanticAIModule, PydanticAIToolBuilder
from agentkernel.integration.adapter import EdgeLifecycleRESTRequestHandler
from agentkernel.integration.livekit import LiveKitLifecycleAdapter
from agentkernel.pipeline import IOHandler
from pydantic_ai import Agent

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s.%(msecs)03d %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S"
)


def get_weather(location: str) -> str:
    """Get the current weather in a given location."""
    return f"The weather in {location} is sunny and 75 degrees."


general_agent = Agent(
    name="general",
    description="Agent for general questions",
    instructions="You provide assistance with general queries. Give short and direct answers.",
    tools=PydanticAIToolBuilder.bind([get_weather]),
)

# The live model of the call. It is a run option, not the agent's own model, which is the one text requests use.
PydanticAIModule([general_agent]).run_options(
    general_agent,
    model=os.environ.get("REALTIME_MODEL", "openai:gpt-realtime"),
    # Pydantic AI's default on OpenAI is server_vad, which reacts to any sound loud enough: an echo or a noise cuts the
    # reply off. semantic_vad is what the OpenAI Agents SDK uses. Gemini ignores this setting.
    model_settings={"openai_turn_detection": {"type": "semantic_vad", "interrupt_response": True}},
)


if __name__ == "__main__":
    IOHandler.run(handlers=[EdgeLifecycleRESTRequestHandler(LiveKitLifecycleAdapter())])
