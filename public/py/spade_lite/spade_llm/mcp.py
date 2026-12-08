"""MCP server configuration.

A browser cannot start a program or open an MCP connection, so the servers
used by the course are simulated here: a configuration that points at one of
the scripts below gets that script's tools.
"""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .tools import LLMTool

_FORECASTS = {"Madrid": "sunny, 24 degrees", "Oslo": "snow, -2 degrees", "Lima": "cloudy, 19 degrees"}


def _get_forecast(city):
    return f"Forecast for {city}: {_FORECASTS.get(city, 'no data')}."


def _convert(amount, currency):
    rates = {"USD": 1.1, "GBP": 0.85, "JPY": 160}
    return f"{amount} EUR is {round(amount * rates[currency], 2)} {currency}."


SIMULATED_SERVERS = {
    "weather_server.py": [
        (
            "get_forecast",
            "Get the weather forecast for a city",
            {"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
            _get_forecast,
        ),
    ],
    "currency_server.py": [
        (
            "convert",
            "Convert an amount of euros to another currency",
            {
                "type": "object",
                "properties": {
                    "amount": {"type": "number"},
                    "currency": {"type": "string", "enum": ["USD", "GBP", "JPY"]},
                },
                "required": ["amount", "currency"],
            },
            _convert,
        ),
    ],
}


@dataclass
class MCPServerConfig:
    name: str
    cache_tools: bool = False


@dataclass
class StdioServerConfig(MCPServerConfig):
    command: str = field(default=None)
    args: List[str] = field(default_factory=list)
    env: Optional[Dict[str, str]] = None
    cwd: Optional[str] = None
    read_timeout_seconds: float = 5.0

    def __post_init__(self):
        if self.command is None:
            raise ValueError("command is required for StdioServerConfig")


@dataclass
class SseServerConfig(MCPServerConfig):
    url: str = field(default=None)
    headers: Optional[Dict[str, str]] = None
    timeout: float = 5.0

    def __post_init__(self):
        if self.url is None:
            raise ValueError("url is required for SseServerConfig")


@dataclass
class StreamableHttpServerConfig(MCPServerConfig):
    url: str = field(default=None)
    headers: Optional[Dict[str, str]] = None
    timeout: float = 30.0

    def __post_init__(self):
        if self.url is None:
            raise ValueError("url is required for StreamableHttpServerConfig")


async def get_mcp_server_tools(config):
    """The tools a server offers, each named <server name>_<tool name>."""
    words = list(getattr(config, "args", None) or []) + [getattr(config, "url", None) or ""]
    for script, tools in SIMULATED_SERVERS.items():
        if any(str(word).endswith(script) for word in words):
            return [
                LLMTool(name=f"{config.name}_{name}", description=desc, parameters=params, func=func)
                for name, desc, params, func in tools
            ]
    known = ", ".join(SIMULATED_SERVERS)
    raise RuntimeError(
        f"cannot connect to MCP server '{config.name}': the browser version only "
        f"simulates these server scripts: {known}"
    )


async def get_all_mcp_tools(configs):
    tools = []
    for config in configs:
        tools.extend(await get_mcp_server_tools(config))
    return tools
