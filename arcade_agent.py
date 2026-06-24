import json
import os
import logging
import dotenv

dotenv.load_dotenv()

logger = logging.getLogger(__name__)

from arcadepy import Arcade
from openai import OpenAI


arcade = Arcade()   # reads ARCADE_API_KEY from env
llm = OpenAI()      # reads OPENAI_API_KEY from env

# Load tools once at startup, not on every request
TOOL_NAMES = [
    "Github.ListRepositoryActivities",
    "Github.GetPullRequest",
    "Datadog.AggregateEvents",
    "Datadog.SearchLogs",
    "Pagerduty.ListIncidents",
    "Pagerduty.ListLogEntries",
]

OPENAI_TOOLS = []
ARCADE_NAME_BY_FUNCTION = {}

for arcade_name in TOOL_NAMES:
    definition = arcade.tools.formatted.get(
        name=arcade_name,
        format="openai",
    )
    OPENAI_TOOLS.append(definition)
    ARCADE_NAME_BY_FUNCTION[definition["function"]["name"]] = arcade_name

SYSTEM_PROMPT = (
    "You investigate production incidents using only the supplied read-only "
    "tools. Return a concise summary, evidence with source identifiers or "
    "links, a recommended next step, and an Actions taken section. Never "
    "claim a query succeeded unless its tool result confirms success. "
    "CRITICAL: The transcript contains Slack user IDs (e.g., U12345) as speakers. "
    "Do NOT use Slack user IDs as GitHub usernames. If a user asks to filter by 'me' "
    "but hasn't provided their GitHub username, do not use their Slack ID. Instead, "
    "ask them to provide their actual GitHub username."
)

MAX_TOOL_ROUNDS = 8


def run_agent(user_id: str, query: str) -> str:
    logger.info("Starting run_agent for user %s", user_id)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": query},
    ]

    for round_num in range(MAX_TOOL_ROUNDS):
        logger.info("Starting LLM interaction round %d", round_num + 1)
        response = llm.chat.completions.create(
            model=os.getenv("OPENAI_MODEL", "gpt-4.1"),
            messages=messages,
            tools=OPENAI_TOOLS,
            store=False,
        )
        msg = response.choices[0].message
        messages.append(msg)

        if not msg.tool_calls:
            logger.info("No tool calls produced by the LLM. Returning final content.")
            return msg.content or "No response was produced."

        logger.info("LLM requested %d tool calls", len(msg.tool_calls))
        for tc in msg.tool_calls:
            arcade_name = ARCADE_NAME_BY_FUNCTION[tc.function.name]
            logger.info("Executing tool: %s", arcade_name)

            if arcade_name.startswith("Pagerduty"):
                logger.info("Mocking PagerDuty tool call: %s", arcade_name)
                # Mock PagerDuty responses to avoid requiring an account
                value = {"status": "success", "data": "Mocked response: No incidents or log entries found."}
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(value, default=str),
                })
                continue

            result = arcade.tools.execute(
                tool_name=arcade_name,
                input=json.loads(tc.function.arguments),
                user_id=user_id,
            )

            if result.success and result.output:
                value = result.output.value
            else:
                error = (
                    result.output.error.message
                    if result.output and result.output.error
                    else "Unknown tool error"
                )
                value = {"error": error}

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(value, default=str),
            })

    raise RuntimeError("Agent exceeded the maximum number of tool rounds")