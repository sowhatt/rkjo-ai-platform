"""MCP stdio transport backed by the official MCP client session."""

from __future__ import annotations

import os
from typing import Any

import anyio
from mcp import ClientSession
from mcp.client.stdio import (
    StdioServerParameters,
    stdio_client,
)

from rkjo_kernel.tools.mcp.transport import (
    MCPTransport,
    MCPTransportError,
    MCPTransportTimeoutError,
)


class StdioMCPTransport(MCPTransport):
    """Synchronous RKJO boundary over a protocol-compliant MCP stdio session.

    Each RKJO request owns a short-lived MCP session:

        start server
        -> initialize
        -> execute request
        -> close session

    This preserves the synchronous MCPTransport contract while ensuring that
    real MCP servers receive the required initialization handshake.

    A persistent MCP session manager can be introduced separately without
    changing callers of MCPTransport.
    """

    def __init__(
        self,
        *,
        command: str,
        args: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
        client_name: str = "rkjo-ai-platform",
        client_version: str = "1.0.0",
    ) -> None:
        normalized_command = command.strip()

        if not normalized_command:
            raise ValueError("MCP stdio command cannot be empty.")

        self.command = normalized_command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.cwd = cwd
        self.client_name = client_name
        self.client_version = client_version

    def request(
        self,
        *,
        method: str,
        params: dict[str, Any],
        headers: dict[str, str],
        timeout_ms: int,
    ) -> Any:
        normalized_method = method.strip()

        if not normalized_method:
            raise ValueError("MCP method cannot be empty.")

        if timeout_ms <= 0:
            raise ValueError("MCP timeout_ms must be greater than zero.")

        # stdio has no HTTP header channel. Authentication/tenant isolation
        # remains enforced by RKJO before this transport boundary.
        _ = headers

        try:
            with anyio.fail_after(timeout_ms / 1000):
                return anyio.run(
                    self._request_async,
                    normalized_method,
                    dict(params),
                )
        except TimeoutError as exc:
            raise MCPTransportTimeoutError(
                f"MCP stdio request timed out after {timeout_ms} ms."
            ) from exc
        except MCPTransportError:
            raise
        except Exception as exc:
            raise MCPTransportError(
                "MCP stdio request failed."
            ) from exc

    async def _request_async(
        self,
        method: str,
        params: dict[str, Any],
    ) -> Any:
        process_env = os.environ.copy()
        process_env.update(self.env)

        server = StdioServerParameters(
            command=self.command,
            args=self.args,
            env=process_env,
            cwd=self.cwd,
        )

        async with stdio_client(server) as (
            read_stream,
            write_stream,
        ):
            async with ClientSession(
                read_stream,
                write_stream,
            ) as session:
                await session.initialize()

                if method == "tools/list":
                    result = await session.list_tools()
                    return result.model_dump(
                        by_alias=True,
                        exclude_none=True,
                    )

                if method == "tools/call":
                    tool_name = params.get("name")
                    arguments = params.get("arguments")

                    if not isinstance(tool_name, str) or not tool_name.strip():
                        raise MCPTransportError(
                            "MCP tools/call requires a tool name."
                        )

                    if arguments is not None and not isinstance(
                        arguments,
                        dict,
                    ):
                        raise MCPTransportError(
                            "MCP tools/call arguments must be an object."
                        )

                    result = await session.call_tool(
                        tool_name,
                        arguments or {},
                    )

                    return result.model_dump(
                        by_alias=True,
                        exclude_none=True,
                    )

                raise MCPTransportError(
                    f"Unsupported MCP stdio method: {method}."
                )
