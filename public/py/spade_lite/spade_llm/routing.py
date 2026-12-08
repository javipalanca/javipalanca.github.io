from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Union


@dataclass
class RoutingResponse:
    """Where an answer goes, and optionally how it is changed on the way."""

    recipients: Union[str, List[str]]
    transform: Optional[Callable[[str], str]] = None
    metadata: Optional[Dict[str, Any]] = None


RoutingFunction = Callable[..., Union[str, RoutingResponse]]
