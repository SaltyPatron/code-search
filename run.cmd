@echo off
rem code-search MCP server (stdio) on HART-DESKTOP. It indexes this machine's Laplace trees (the core repos on whatever branch is
rem checked out here, and the trees hart-server's index does not hold) into
rem their own collections on hart-server's Qdrant, and a search also asks hart-server's collections (its /repos/src), so
rem one search covers both. Models are this machine's llama.cpp services.
rem   run.cmd                                    the MCP server
rem   run.cmd index ^| watch ^| search QUERY...   codesearch.py's commands, with the same environment
set "CODESEARCH_ROOTS=Laplace=E:\Repositories\Laplace\Laplace;E:\Repositories\Laplace\Laplace-Engine;E:\Repositories\Laplace\Laplace-Native;E:\Repositories\Laplace\Laplace-postgres;E:\Repositories\Laplace\Laplace-Operations;E:\Repositories\Laplace\Laplace-Wiki;E:\Repositories\Laplace\Laplace-Refactor;E:\Repositories\Laplace\Laplace-MCP;E:\Repositories\Laplace\Laplace-UCI;E:\Repositories\Laplace\Laplace-Conventional"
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
