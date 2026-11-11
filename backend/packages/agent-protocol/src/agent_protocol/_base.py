from pydantic import BaseModel, ConfigDict


class ProtocolModel(BaseModel):
    """Base for every message exchanged between the API and the runner.

    Instances are immutable. Unknown fields are ignored rather than rejected: the
    runner is baked into the sandbox image and the API is deployed separately, so
    either side may briefly be newer than the other.
    """

    model_config = ConfigDict(frozen=True, extra="ignore")
