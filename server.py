"""code-search: an MCP server for semantic search over the Laplace repositories.

Vectors live in Qdrant on this host; embeddings and reranking are the llama.cpp services on the Windows machine
(codesearch.py says which). Register with Claude Code:

  claude mcp add --scope user code-search -- uv run --directory /home/ahart/tools/code-search python server.py
"""
from typing import Literal

from mcp.server.mcpserver import MCPServer

import codesearch

server = MCPServer(
    name="code-search",
    instructions="Semantic search over every Laplace repository (the SaltyPatron/Laplace monorepo, Laplace-Native, "
                 "Laplace-postgres, Laplace-Engine, Laplace-Wiki, Laplace-Operations): code, SQL, recipes and docs. "
                 "Use it to find where something is designed or implemented before reading files.",
)


@server.tool(description="Find the code and documentation most relevant to a question, across every Laplace repository. "
                         "Returns ranked chunks with repo, path, line range and text. scope: all, code or prose. "
                         "repo: limit to one repository directory name, such as Laplace or Laplace-Engine.")
def search(query: str, k: int = 10, scope: Literal["all", "code", "prose"] = "all", repo: str | None = None) -> list[dict]:
    return codesearch.search(query, k=max(1, min(k, 50)), scope=scope, repo=repo)


@server.tool(description="Bring the index up to date. With paths: only those files (reread if they changed, removed if "
                         "they were deleted). Without: every file whose size, time or content changed since the last index; "
                         "unchanged files are not read. The code-search-watch service already does this as files change.")
def reindex(paths: list[str] | None = None) -> str:
    return codesearch.index_paths(paths, log=lambda m: None) if paths else codesearch.index(log=lambda m: None)


if __name__ == "__main__":
    server.run("stdio")
