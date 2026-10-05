@echo off
rem code-search MCP server (stdio) on HART-DESKTOP. It indexes this machine's Laplace trees (the core repos on whatever branch is
rem checked out here, and the trees hart-server's index does not hold) into
rem their own collections on hart-server's Qdrant, and a search also asks hart-server's collections (its /repos/src), so
rem one search covers both. Models are this machine's llama.cpp services.
rem   run.cmd                                    the MCP server
rem   run.cmd index ^| watch ^| search QUERY...   codesearch.py's commands, with the same environment
set "CODESEARCH_ROOTS=Laplace=D:\Repositories\Laplace\monorepo;D:\Repositories\Laplace\Laplace-Engine;D:\Repositories\Laplace\Laplace-Native;D:\Repositories\Laplace\Laplace-postgres;D:\Repositories\Laplace\Laplace-Operations;D:\Repositories\Laplace\Laplace-Wiki;D:\Repositories\Laplace\Laplace-Refactor;D:\Repositories\Laplace\Laplace-MCP;D:\Repositories\Laplace\Laplace-Prototype;D:\Repositories\Laplace\Laplace-Conventional;D:\Repositories\Laplace\Laplace_Hartonomous-Old-;D:\Repositories\Laplace\Laplace-Patreon;D:\Repositories\Laplace\Laplace-Research;D:\Repositories\Laplace\Laplace-Scratch;D:\Repositories\Laplace_Instances\Laplace-Space-Game;D:\Repositories\Laplace_Instances\Laplace_Research"
set "CODESEARCH_EMBED_HOST=http://127.0.0.1"
set "CODESEARCH_QDRANT=http://192.168.1.2:6333"
set "CODESEARCH_CODE_COLLECTION=laplace-desktop-code"
set "CODESEARCH_TEXT_COLLECTION=laplace-desktop-text"
set "CODESEARCH_ALSO_CODE=laplace-code"
set "CODESEARCH_ALSO_TEXT=laplace-text"
set "CODESEARCH_STATE=%~dp0state-hart-desktop.json"
set "PYTHONIOENCODING=utf-8"
if "%~1"=="" (
  uv run --quiet --directory "%~dp0." python server.py
) else (
  uv run --quiet --directory "%~dp0." python codesearch.py %*
)
