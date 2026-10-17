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
    instructions="Semantic search over every Laplace repository: the core (the SaltyPatron/Laplace monorepo, Laplace-Native, "
                 "Laplace-postgres, Laplace-Engine, Laplace-Wiki, Laplace-Operations) and the rest of the user's Laplace work, "
                 "which holds much of its context: Laplace-Refactor (generics, reuse, contracts, the clean-machine lifecycle), "
                 "Laplace-Conventional (training a conventional model on the corpus to compare against), Laplace-Prototype, "
                 "Laplace-MCP, Laplace-Research, Laplace-Patreon, Laplace-Scratch, Laplace_Hartonomous-Old- and the "
                 "Laplace_Instances trees, wherever this machine's roots (CODESEARCH_ROOTS) hold them. Code, SQL, recipes and "
                 "docs. Use it to find where something is designed or implemented before reading files, and search the "
                 "earlier iterations (repo=Laplace-Refactor, ...) when a question is about design history or reuse.",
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
    if not codesearch.KEY:
        raise SystemExit("CODESEARCH_KEY is not set: the Qdrant and llama.cpp services' key comes from the environment")
    server.run("stdio")
