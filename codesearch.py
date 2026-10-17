#!/usr/bin/env python3
"""Semantic search over the Laplace repositories, on the local embedding stack.

Embeddings and reranking are the llama.cpp services on 192.168.1.3 (jina-code-embeddings-1.5b :8711, 1536-d, for code;
Qwen3-Embedding-0.6B :8713, 1024-d, for prose; Qwen3-Reranker-0.6B :8712). Vectors are in Qdrant on this host. Code and
prose go to separate collections, since the two models' vectors differ in size; a search asks both and reranks the union.

  codesearch.py index [--force] [ROOT...]   only files changed since the last index are read (state.json); --force rereads all
  codesearch.py files PATH...       these files only: reread if changed, removed if deleted
  codesearch.py watch               reindex files as they change (the code-search-watch user service runs this)
  codesearch.py search QUERY...     the best chunks across code and prose, reranked, with file and lines
"""
import concurrent.futures as cf, hashlib, json, os, sys, time, urllib.error, urllib.request, uuid

# CODESEARCH_ROOTS: roots separated by os.pathsep, each PATH or LABEL=PATH; the label is the repo name a chunk carries and
# the first part of its path (default: the root's directory name). A root inside another root is indexed under its own label.
_roots = [r for r in os.environ.get("CODESEARCH_ROOTS", "").split(os.pathsep) if r] or [
    "/repos/src/Laplace", "/repos/src/Laplace-Native", "/repos/src/Laplace-postgres", "/repos/src/Laplace-Engine",
    "/repos/src/Laplace-Wiki", "/repos/src/Laplace-Operations"]
LABELS = {}
for _r in _roots:
    _label, _, _path = _r.rpartition("=")
    _path = os.path.abspath(_path); LABELS[_path] = _label or os.path.basename(_path)
ROOTS = list(LABELS)
EMBED_HOST = os.environ.get("CODESEARCH_EMBED_HOST", "http://192.168.1.3")
KEY = os.environ.get("CODESEARCH_KEY", "")                            # the services' key (Qdrant api-key, llama.cpp Bearer): the host's, never a default
QDRANT = os.environ.get("CODESEARCH_QDRANT", "http://localhost:6333")
CODE = {"collection": os.environ.get("CODESEARCH_CODE_COLLECTION", "laplace-code"), "port": 8711, "dim": 1536,
        "doc": "Candidate code snippet:\n", "query": "Find the most relevant code snippet given the following query:\n"}
TEXT = {"collection": os.environ.get("CODESEARCH_TEXT_COLLECTION", "laplace-text"), "port": 8713, "dim": 1024,
        "doc": "", "query": "Instruct: Given a question, retrieve passages that answer it\nQuery: "}
# CODESEARCH_ALSO_CODE, CODESEARCH_ALSO_TEXT: other collections of the same models a search also asks (comma-separated)
ALSO = {id(CODE): [c for c in os.environ.get("CODESEARCH_ALSO_CODE", "").split(",") if c],
        id(TEXT): [c for c in os.environ.get("CODESEARCH_ALSO_TEXT", "").split(",") if c]}
RERANK_PORT = 8712
PROSE = {".md", ".txt", ".rst"}
CODEEXT = {".c", ".h", ".cc", ".cpp", ".hpp", ".cs", ".sql", ".in", ".toml", ".tsv", ".sh", ".ps1", ".py", ".ts", ".tsx", ".js",
           ".json", ".yml", ".yaml", ".recipe", ".cmake", ".control", ".env", ".lmf", ".ttl"}
NAMES = {"CMakeLists.txt", "Makefile", "source", "order", "Dockerfile"}
SKIP = {".git", "site", "build", "out", "node_modules", "bin", "obj", ".venv", "__pycache__", "vcpkg_installed", "dist"}
LINES, OVERLAP, BUDGET, MAXFILE, BATCH = 60, 6, 900, 1 << 20, 32       # BUDGET: tokens a chunk may hold; each request slot holds 1024

def call(url, body=None, method=None, headers=None, tries=6):
    """One request; a dropped connection, a timeout or a 5xx is tried again with backoff, a 4xx is the caller's."""
    h = {"Content-Type": "application/json", **(headers or {})}
    data = None if body is None else json.dumps(body).encode()
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=300) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == tries - 1: raise
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
            if attempt == tries - 1: raise
        time.sleep(min(30, 2 ** attempt))

def service_key():
    """The key Qdrant and the llama.cpp services take. Unset, nothing is asked of them."""
    if not KEY: raise RuntimeError("CODESEARCH_KEY is not set: the Qdrant and llama.cpp services' key comes from the environment")
    return KEY

def qd(path, body=None, method=None):
    return call(QDRANT + path, body, method, {"api-key": service_key()})

def embed(kind, texts):
    d = call(f"{EMBED_HOST}:{kind['port']}/v1/embeddings", {"input": texts}, headers={"Authorization": f"Bearer {service_key()}"})
    return [x["embedding"] for x in sorted(d["data"], key=lambda x: x["index"])]

def rerank(query, docs):
    d = call(f"{EMBED_HOST}:{RERANK_PORT}/v1/rerank", {"query": query, "documents": docs}, headers={"Authorization": f"Bearer {service_key()}"})
    return {r["index"]: r["relevance_score"] for r in d["results"]}

def kind_of(path):
    ext = os.path.splitext(path)[1]
    if ext in PROSE: return TEXT
    if ext in CODEEXT or os.path.basename(path) in NAMES: return CODE
    return None

def ensure(kind):
    try: qd(f"/collections/{kind['collection']}")
    except Exception:
        qd(f"/collections/{kind['collection']}", {"vectors": {"size": kind["dim"], "distance": "Cosine", "on_disk": True}}, "PUT")
        qd(f"/collections/{kind['collection']}/index", {"field_name": "path", "field_schema": "keyword"}, "PUT")

def line_tokens(kind, text):
    """Tokens per line, by the embedding model's own tokenizer (one call per file)."""
    r = call(f"{EMBED_HOST}:{kind['port']}/tokenize", {"content": text, "with_pieces": True}, headers={"Authorization": f"Bearer {service_key()}"})
    counts, n = [], 0
    for t in r["tokens"]:
        n += 1
        for _ in range(str(t.get("piece", "")).count("\n")): counts.append(n); n = 0
    counts.append(n)
    return counts

def cut(line, toks):
    """A line longer than a chunk: the part of it that fits, by its share of tokens."""
    return line[: max(1, len(line) * BUDGET // max(toks, 1) * 9 // 10)]

def chunks(root, path, kind=None):
    try: raw = open(path, encoding="utf-8", errors="replace").read()
    except OSError: return []
    kind = kind or kind_of(path); lines = raw.splitlines()
    if not lines: return []
    toks = line_tokens(kind, raw)
    rel, out, start = rel_of(root, path), [], 0
    budget = BUDGET - len(rel) // 2                                         # the path rides along in the embedded text
    while start < len(lines):
        end, size = start, 0
        while end < len(lines) and end - start < LINES and size + (toks[end] if end < len(toks) else 0) <= budget:
            size += toks[end] if end < len(toks) else 0; end += 1
        if end == start:                                                     # one line longer than a chunk: its first part
            text = cut(lines[start], toks[start] if start < len(toks) else BUDGET); end = start + 1
        else:
            text = "\n".join(lines[start:end])
        if text.strip():
            out.append({"id": str(uuid.uuid5(uuid.NAMESPACE_URL, rel + "\0" + hashlib.sha1(text.encode()).hexdigest())),
                        "payload": {"repo": LABELS[root], "path": rel, "start": start + 1, "end": end, "text": text}})
        if end >= len(lines): break
        start = max(end - OVERLAP, start + 1)
    return out

def walk(roots):
    for root in roots:
        for d, dirs, fs in os.walk(root):
            dirs[:] = [x for x in dirs if x not in SKIP and not x.startswith(".") and os.path.join(d, x) not in LABELS]   # a nested root is its own
            for f in fs:
                p = os.path.join(d, f); k = kind_of(p)
                if k and os.path.isfile(p) and os.path.getsize(p) <= MAXFILE: yield root, p, k   # a link to nowhere (another machine's path) is not a file

def existing(kind, rel):
    ids, off = set(), None
    while True:
        body = {"filter": {"must": [{"key": "path", "match": {"value": rel}}]}, "limit": 1000, "with_payload": False, "with_vector": False}
        if off: body["offset"] = off
        r = qd(f"/collections/{kind['collection']}/points/scroll", body, "POST")["result"]
        ids.update(p["id"] for p in r["points"]); off = r.get("next_page_offset")
        if not off: return ids

STATE = os.environ.get("CODESEARCH_STATE") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")

def load_state():
    try: return json.load(open(STATE))
    except (OSError, ValueError): return {}

def save_state(st):
    tmp = STATE + ".tmp"; json.dump(st, open(tmp, "w")); os.replace(tmp, STATE)

def sha1_of(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def root_of(path):
    path = os.path.abspath(path)
    best = [r for r in ROOTS if path == r or path.startswith(r + os.sep)]
    return max(best, key=len) if best else None

def indexable(path):
    root = root_of(path)
    if not root or not os.path.isfile(path): return None
    rel = os.path.relpath(path, root).split(os.sep)
    if any(x in SKIP or x.startswith(".") for x in rel[:-1]): return None
    k = kind_of(path)
    return (root, path, k) if k and os.path.getsize(path) <= MAXFILE else None

def rel_of(root, path): return LABELS[root] + "/" + os.path.relpath(path, root).replace(os.sep, "/")

def apply(changed, deleted, log=print):
    """Embed what changed files hold now and is not stored; remove what they no longer hold; remove deleted files."""
    for k in (CODE, TEXT): ensure(k)
    todo, stale = [], {CODE["collection"]: [], TEXT["collection"]: []}
    for root, path, k in changed:
        cs = chunks(root, path, k); have = existing(k, rel_of(root, path)); want = {c["id"] for c in cs}
        todo += [(k, c) for c in cs if c["id"] not in have]
        stale[k["collection"]] += list(have - want)
        other = TEXT if k is CODE else CODE                                      # a file whose kind changed leaves the other collection
        stale[other["collection"]] += list(existing(other, rel_of(root, path)))
    for rel in deleted:
        for k in (CODE, TEXT):
            qd(f"/collections/{k['collection']}/points/delete?wait=true", {"filter": {"must": [{"key": "path", "match": {"value": rel}}]}}, "POST")
    for coll, ids in stale.items():
        for i in range(0, len(ids), 1000): qd(f"/collections/{coll}/points/delete?wait=true", {"points": ids[i:i + 1000]}, "POST")
    def one(batch):
        k = batch[0][0]; vecs = embed(k, [k["doc"] + c["payload"]["path"] + "\n" + c["payload"]["text"] for _, c in batch])
        qd(f"/collections/{k['collection']}/points?wait=true", {"points": [{"id": c["id"], "vector": v, "payload": c["payload"]} for (_, c), v in zip(batch, vecs)]}, "PUT")
        return len(batch)
    groups = {}
    for k, c in todo: groups.setdefault(k["collection"], []).append((k, c))
    batches = [g[i:i + BATCH] for g in groups.values() for i in range(0, len(g), BATCH)]
    done = 0
    with cf.ThreadPoolExecutor(6) as ex:
        for n in ex.map(one, batches): done += n
    summary = f"{len(changed)} files changed, {len(deleted)} deleted; {done} chunks embedded, {sum(map(len, stale.values()))} stale chunks removed"
    log(summary); return summary

def index(roots=ROOTS, force=False, log=print):
    """Only files whose size, time or content changed since the last index are read; deleted files are removed."""
    st = load_state(); now = {}; changed = []
    for root, path, k in walk(roots):
        s = os.stat(path); rec = st.get(path)
        if not force and rec and rec["size"] == s.st_size and rec["mtime"] == s.st_mtime_ns: now[path] = rec; continue
        sha = sha1_of(path)
        if not force and rec and rec["sha"] == sha: now[path] = {**rec, "mtime": s.st_mtime_ns}; continue
        changed.append((root, path, k)); now[path] = {"size": s.st_size, "mtime": s.st_mtime_ns, "sha": sha, "rel": rel_of(root, path)}
    deleted = [rec["rel"] for p, rec in st.items() if p not in now and root_of(p) in roots]
    summary = apply(changed, deleted, log)
    for p in [p for p in st if p not in now and root_of(p) in roots]: st.pop(p)
    st.update(now); save_state(st); return summary

def index_paths(paths, log=print):
    """These files only: re-read if they changed, removed if they are gone."""
    st = load_state(); changed, deleted = [], []
    for p in {os.path.abspath(x) for x in paths}:
        it = indexable(p)
        if it:
            s = os.stat(p); sha = sha1_of(p); rec = st.get(p)
            if rec and rec["sha"] == sha: st[p] = {**rec, "size": s.st_size, "mtime": s.st_mtime_ns}; continue
            changed.append(it); st[p] = {"size": s.st_size, "mtime": s.st_mtime_ns, "sha": sha, "rel": rel_of(it[0], p)}
        elif not os.path.exists(p) and p in st: deleted.append(st.pop(p)["rel"])
    summary = apply(changed, deleted, log) if changed or deleted else "nothing changed"
    save_state(st); return summary

def watch():
    """Reindex files as they change: changes are gathered for a few seconds, then only those files are read."""
    from watchfiles import watch as wf, DefaultFilter
    class F(DefaultFilter):
        def __call__(self, change, path):
            return super().__call__(change, path) and not any(x in SKIP for x in path.split(os.sep))
    print("watching", ", ".join(ROOTS), flush=True)
    for changes in wf(*ROOTS, watch_filter=F(), debounce=3000, step=500, rust_timeout=0):
        paths = {p for _, p in changes}
        try: index_paths(paths, log=lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
        except Exception as e: print(time.strftime("%H:%M:%S"), "failed:", e, flush=True)

def search(query, k=10, scope="all", repo=None):
    kinds = [x for x in (CODE, TEXT) if scope == "all" or (scope == "code") == (x is CODE)]
    flt = {"must": [{"key": "repo", "match": {"value": repo}}]} if repo else None
    hits = []
    for kind in kinds:
        v = embed(kind, [kind["query"] + query])[0]
        body = {"vector": v, "limit": k * 3, "with_payload": True}
        if flt: body["filter"] = flt
        for coll in [kind["collection"], *ALSO[id(kind)]]:
            hits += qd(f"/collections/{coll}/points/search", body, "POST")["result"]
    if not hits: return []
    scores = rerank(query, [h["payload"]["path"] + "\n" + h["payload"]["text"] for h in hits])
    ranked = sorted(range(len(hits)), key=lambda i: -scores.get(i, -1e9))
    out, seen = [], set()
    for i in ranked:
        p = hits[i]["payload"]; key = (p["path"], p["start"])
        if key in seen: continue
        seen.add(key); out.append({"score": round(scores.get(i, 0), 4), **p})
        if len(out) == k: break
    return out

if __name__ == "__main__":
    if sys.argv[1:2] in (["index"], ["files"], ["watch"], ["search"]) and not KEY:
        sys.exit("CODESEARCH_KEY is not set: the Qdrant and llama.cpp services' key comes from the environment")
    if sys.argv[1:2] == ["index"]:
        args = [a for a in sys.argv[2:] if a != "--force"]
        index(args or ROOTS, force="--force" in sys.argv)
    elif sys.argv[1:2] == ["files"]:
        index_paths(sys.argv[2:])
    elif sys.argv[1:2] == ["watch"]:
        watch()
    elif sys.argv[1:2] == ["search"]:
        for h in search(" ".join(sys.argv[2:])):
            print(f"{h['score']:.3f}  {h['path']}:{h['start']}-{h['end']}")
            print("        " + h["text"][:400].replace("\n", "\n        "))
    else:
        print(__doc__)
