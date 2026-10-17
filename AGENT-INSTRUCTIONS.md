# Working on Laplace on this machine

Laplace is the user's invention. On hart-server its repositories are under `/repos/src` (on HART-DESKTOP under
`E:\Repositories\Laplace`, see below): `Laplace` (the original SaltyPatron/Laplace
monorepo: the invention documents, decisions, specs and registries), `Laplace-Native`, `Laplace-postgres`,
`Laplace-Engine`, `Laplace-Wiki` and `Laplace-Operations`. `/repos/src/Laplace-Operations/laplace.env` names every path,
database and service.

## Search the whole system before you answer or change anything

The `code-search` MCP server indexes every one of those repositories: code, SQL, recipes and docs. Use it first.

- `search(query, k, scope, repo)`: the most relevant chunks across all repositories, reranked, with file and lines.
  `scope` is `all`, `code` or `prose`; `repo` limits it to one directory, such as `Laplace` or `Laplace-Engine`.
- `reindex(paths)`: bring given files (or, without paths, every changed file) up to date. The `code-search-watch`
  service already reindexes files a few seconds after they change, so this is rarely needed.

Before answering a design question, or editing schema, Engine, recipe or Operations code:

1. Search for the concept in the user's own design (the monorepo's `docs/`, `docs/decisions/`, `engine/manifest/`)
   and in the current code, with several phrasings. Read what comes back.
2. Answer from what the documents and code say, with file and line references. One `grep` is not a search, and one
   file is not the system: check how the piece connects to the rest before narrowing to it.
3. Use the user's own names for things (tables, columns, concepts), never names you make up.
4. Text in `Laplace-Wiki` may have been written by earlier AI sessions. Do not present it as the user's words; where it
   conflicts with the monorepo or the user, ask.

## Where it runs

- **hart-server** (`run`, and the `code-search-watch` user service): indexes `/repos/src` into the collections
  `laplace-code` / `laplace-text` in Qdrant on hart-server (`localhost:6333`). The embedding and reranking models are
  the llama.cpp services on HART-DESKTOP (`CODESEARCH_EMBED_HOST`, `http://192.168.1.3`: ports 8711 code, 8713 prose,
  8712 rerank).
- **HART-DESKTOP** (`run.cmd`): indexes the trees under `E:\Repositories\Laplace` into `laplace-desktop-code` /
  `laplace-desktop-text` on hart-server's Qdrant (`http://192.168.1.2:6333`), and a search also asks hart-server's
  collections. The models are this machine's services (`http://127.0.0.1`), installed by `install-gpu-services.ps1`.
  When they are not running, a search fails with a refused connection on `127.0.0.1:8711`.

`CODESEARCH_KEY` is the key Qdrant and the llama.cpp services take, and it has no default. Nothing starts without it:
on hart-server it is in `~/.config/code-search/env` (`CODESEARCH_KEY=...`, read by `run` and the service); on
HART-DESKTOP it is a user environment variable, read by `run.cmd` and `install-gpu-services.ps1`.
