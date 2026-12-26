"""Context-sensitive retrieval of film-craft cards backed by studio_registry.catalog."""

from pathlib import Path
from studio_registry.catalog import KNOWLEDGE_JSON, retrieve_cards

LIB = Path(KNOWLEDGE_JSON)


def retrieve(query="", limit=12):
    return retrieve_cards(query, limit)
