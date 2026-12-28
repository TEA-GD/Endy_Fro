"""Import the receiver's daily JSONL archives through the scheduled parser worker."""

import json

from agent_receiver import EventReceiver, normalize_event
from EndyAgentEvents import INSERT, MIGRATIONS, NAME


def parse(raw):
    try:
        event = json.loads(raw)
        return normalize_event(event, EventReceiver.reported_agent(event))
    except RecursionError as error:
        raise ValueError("agent archive record is nested too deeply") from error


def adapt(record):
    # The live receiver keys duplicate detection by the event's agent and UUID.
    # The generic importer sets source to the schedule label, so restore the agent.
    return {**record, "source": record["host"]}
