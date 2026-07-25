"""Interaction / journey / wiki graph — advisory; never writes facts."""

from graph.client import GraphClient, NullGraphClient, get_graph_client
from graph.journey import JourneyContext, journey_context
from graph.memory import InMemoryGraphClient
from graph.write import link_wikipedia, record_interaction

__all__ = [
    "GraphClient",
    "InMemoryGraphClient",
    "JourneyContext",
    "NullGraphClient",
    "get_graph_client",
    "journey_context",
    "link_wikipedia",
    "record_interaction",
]
