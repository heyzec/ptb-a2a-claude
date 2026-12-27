from abc import ABC, abstractmethod
from typing import ClassVar

from a2a.types.a2a_pb2 import AgentExtension, Artifact, Message
from google.protobuf.json_format import MessageToDict

# What a protobuf `Struct` can hold: JSON values only (numbers all become floats on the wire).
JsonValue = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]
JsonObject = dict[str, JsonValue]


class DataExtension(ABC):
    """Base class for an A2A extension that modifies data."""

    uri: ClassVar[str]
    required: ClassVar[bool] = False

    @abstractmethod
    def declaration(self) -> AgentExtension:
        """[For server use] Fetch the extension metadata on the agent card."""

    @classmethod
    def tag(cls, target: Message | Artifact, payload: JsonObject | None = None) -> None:
        """[For server use] Add extension data (payload) and metadata (URI) into the Message or Artifact."""
        if cls.uri not in target.extensions:
            target.extensions.append(cls.uri)
        if payload is not None:
            target.metadata.update({cls.uri: payload})

    @classmethod
    def payload_of(cls, target: Message | Artifact) -> JsonObject | None:
        """[For client use] The payload under the URI in `target.metadata`, or None when empty."""
        if cls.uri not in target.extensions:
            return None
        payload = MessageToDict(target.metadata).get(cls.uri)
        return payload if isinstance(payload, dict) else {}
