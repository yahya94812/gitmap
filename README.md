<div align="center">

```
     _ _                        
  __| (_) |_ _ __ ___   __ _ _ __  
 / _` | | __| '_ ` _ \ / _` | '_ \ 
| (_| | | |_| | | | | | (_| | |_) |
 \__, |_|\__|_| |_| |_|\__,_| .__/ 
 |___/                       |_|    
```

**Map every relationship across your GitHub namespace — in one command.**

[![Python](https://img.shields.io/badge/python-3.9%2B-blue?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green?style=flat-square)](LICENSE)
[![GitHub stars](https://img.shields.io/github/stars/yourusername/gitmap?style=flat-square&color=yellow)](https://github.com/yourusername/gitmap/stargazers)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen?style=flat-square)](CONTRIBUTING.md)

</div>

---

> **GitHub has no idea how your repositories relate to each other.**
> No dependency graph. No submodule tree. No "what breaks if I update this."
> Just an infinite scroll of repo cards and a search bar.
>
> `gitmap` fixes that.

---

## The problem, exactly

You have 30 repositories. Five of them are shared libraries. Three projects use those libraries as submodules. One shared library itself has submodules. You want to know: **if I change `ui-core`, what breaks?**

GitHub cannot answer that. You'd have to open every repo, read every `.gitmodules`, build the graph in your head. It takes 20 minutes and you'll miss something.

```
$ python gitmap.py

Scanning repositories for @yourname …
Found 47 repositories

  ✓ web-app         → ['ui-core', 'api-client']
  ✓ mobile-app      → ['ui-core']
  ✓ ui-core         → ['design-tokens']
  ✓ design-tokens
  ✓ api-client      → ['auth-lib']
  ... (42 more)

✓ 12 root repositories
✓ 8 submodule repositories

📦 web-app  (depth 3)
   ├── ui-core
   │   └── design-tokens
   └── api-client
       └── auth-lib

📦 mobile-app  (depth 2)
   └── ui-core
       └── design-tokens

📊 Most Depended Upon:
   • ui-core     → used by 2 repos
   • auth-lib    → used by 1 repo

✅ Analysis complete!
📄 yourname_repo_structure.json
📄 yourname_repo_structure.md
```

That took 4 seconds.

---

## What you get

| | |
|---|---|
| **Dependency tree** | Full submodule hierarchy from every root repo down to the leaves |
| **Reverse map** | For any repo — which other repos depend on it |
| **Depth scoring** | Maximum chain length per root, so you know which repos are load-bearing |
| **Diamond detection** | Shared submodules appear in every branch that uses them, not just the first |
| **Cycle detection** | Circular submodule references are flagged with `↻` instead of hanging forever |
| **External submodule warnings** | Cross-account submodules are surfaced with `⚠`, never silently dropped |
| **Rate-limit safe** | Reads GitHub's `X-RateLimit-*` headers, sleeps and retries — results are always complete |
| **Fast** | Parallel API calls via `ThreadPoolExecutor` — a 100-repo account takes ~10s, not ~100s |
| **Two export formats** | Structured JSON for pipelines, clean Markdown for your wiki |

---

## Quickstart

**1. Clone**
```bash
git clone https://github.com/yourusername/gitmap.git
cd gitmap
```

**2. Install the one dependency**
```bash
pip install requests
```

**3. Run**
```bash
python gitmap.py
```

```
Enter GitHub username: yourname
Token (optional, Enter to skip): ghp_...
```

Done. Two files land in your working directory:

```
yourname_repo_structure.json
yourname_repo_structure.md
```

---

## Token or no token?

| | No token | With token |
|---|---|---|
| Repos scanned | Public only | Public + private |
| Rate limit | **60 req/hr** — hits the wall at ~60 repos | 5 000 req/hr |
| Recommended for | Quick public profile scan | Your own account |

Generate a token at **GitHub → Settings → Developer Settings → Personal Access Tokens → Tokens (classic)**.
Required scope: `repo` (for private repos) — or no scope at all if you only need public.

---

## Output files

### `yourname_repo_structure.json`

Every relationship, machine-readable. Pipe it into your own tooling, CI pipeline, or dashboard.

```json
{
  "roots": ["web-app", "mobile-app"],
  "dependencies": {
    "web-app":    ["ui-core", "api-client"],
    "mobile-app": ["ui-core"],
    "ui-core":    ["design-tokens"],
    "api-client": ["auth-lib"]
  },
  "reverse_dependencies": {
    "ui-core":      ["web-app", "mobile-app"],
    "design-tokens":["ui-core"],
    "api-client":   ["web-app"],
    "auth-lib":     ["api-client"]
  },
  "submodules": ["api-client", "auth-lib", "design-tokens", "ui-core"],
  "skipped_external": {}
}
```

### `yourname_repo_structure.md`

Human-readable report with dependency trees, complexity rankings, and a complete repo list. Drop it straight into your GitHub wiki.

---

## Edge cases handled

**Diamond dependencies** — if `web-app` and `mobile-app` both use `ui-core`, `ui-core` appears in both branches. Earlier versions of this kind of tool would silently cut it from the second branch. `gitmap` doesn't.

**Cycles** — if repo A lists repo B as a submodule and B lists A, the tree prints up to the cycle point and marks it `↻`. No infinite loops.

**External submodules** — if you submodule a repo from someone else's account, `gitmap` surfaces it with a `⚠` warning rather than pretending it doesn't exist.

**Rate limits** — `gitmap` reads GitHub's response headers on every request. When fewer than 5 requests remain in the current window, it sleeps until the window resets and continues. You'll never get a silent partial result.

---

## Roadmap

- [ ] Interactive HTML graph (D3.js, click to explore)
- [ ] GitHub Actions integration — run on push, comment tree diff on PRs
- [ ] `--watch` mode — poll for changes and re-export
- [ ] Cross-org submodule tracking
- [ ] `--from repo-name` flag — show only the subgraph rooted at one repo
- [ ] Stale submodule detection — flag pinned commits that are N versions behind

---

## Contributing

Found a bug? Have a use case `gitmap` doesn't cover?

1. Fork the repo
2. Create a branch: `git checkout -b fix/your-fix`
3. Make your change, add a test if applicable
4. Open a PR — describe what you changed and why

All contributions welcome, from typo fixes to new features.

---

## License

MIT — use it, fork it, build on top of it.

---

<div align="center">

**You shouldn't need to reverse-engineer your own GitHub account.**

⭐ **Star this if it saved you time** ⭐

</div>
