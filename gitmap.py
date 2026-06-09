import requests
import json
import base64
import time
import warnings
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, List, Set, Optional, Tuple


class RepoRelationshipAnalyzer:
    def __init__(self, username: str, token: str = None, max_workers: int = 10):
        """
        Initialize GitHub repository relationship analyzer.

        Args:
            username:    GitHub username to scan.
            token:       Optional GitHub personal access token (required for
                         private repos and to raise the rate-limit to 5 000 req/hr).
            max_workers: Thread-pool size for parallel submodule checks (default 10).
        """
        self.username = username
        self.max_workers = max_workers
        self.headers = {"Accept": "application/vnd.github+json"}
        if token:
            self.headers["Authorization"] = f"token {token}"
        self.base_url = "https://api.github.com"

        # Rate-limit state (updated from response headers)
        self._rate_remaining: Optional[int] = None
        self._rate_reset_at: Optional[float] = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get(self, url: str, params: dict = None) -> requests.Response:
        """
        Thin wrapper around requests.get that:
        - injects auth headers
        - proactively sleeps when < 5 requests remain before the reset window
        - retries once on 429 / 403 rate-limit responses with the correct backoff
        """
        for attempt in range(2):
            # Proactive sleep when we are almost out of quota
            if self._rate_remaining is not None and self._rate_remaining < 5:
                wait = max(0, (self._rate_reset_at or 0) - time.time()) + 1
                warnings.warn(
                    f"GitHub rate-limit nearly exhausted — sleeping {wait:.0f}s "
                    f"(remaining={self._rate_remaining}). Results will be complete.",
                    stacklevel=3,
                )
                time.sleep(wait)

            response = requests.get(url, headers=self.headers, params=params, timeout=15)

            # Update rate-limit counters from response headers
            try:
                self._rate_remaining = int(response.headers.get("X-RateLimit-Remaining", -1))
                self._rate_reset_at = float(response.headers.get("X-RateLimit-Reset", 0))
            except (TypeError, ValueError):
                pass

            if response.status_code in (429, 403) and attempt == 0:
                retry_after = int(response.headers.get("Retry-After", 60))
                reset_in = max(0, (self._rate_reset_at or 0) - time.time()) + 1
                sleep_for = max(retry_after, reset_in)
                warnings.warn(
                    f"Rate-limited by GitHub (HTTP {response.status_code}). "
                    f"Retrying in {sleep_for:.0f}s …",
                    stacklevel=3,
                )
                time.sleep(sleep_for)
                continue  # retry

            return response

        return response  # return whatever we got after the retry

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------

    def get_all_repos(self) -> List[Dict]:
        """Fetch every repository visible to the configured credentials."""
        repos: List[Dict] = []
        page = 1

        # Authenticated → use /user/repos (includes private repos you own)
        # Unauthenticated → public repos only via /users/{name}/repos
        if "Authorization" in self.headers:
            url = f"{self.base_url}/user/repos"
            base_params = {"per_page": 100, "affiliation": "owner"}
        else:
            url = f"{self.base_url}/users/{self.username}/repos"
            base_params = {"per_page": 100, "type": "public"}

        while True:
            params = {**base_params, "page": page}
            response = self._get(url, params=params)

            if response.status_code != 200:
                print(f"  ✗ Failed to fetch repos (HTTP {response.status_code}): {response.text[:120]}")
                break

            data = response.json()
            if not data:
                break

            repos.extend(data)
            page += 1

        return repos

    def get_submodules(
        self, repo_name: str, repo_owner: str = None
    ) -> Tuple[List[str], List[str]]:
        """
        Parse .gitmodules for *repo_name* and return two lists:
          - own_submodules:      submodule repos that belong to this GitHub account
          - external_submodules: submodule repos that point to a different owner

        Previously, external submodules were silently discarded.  Now they are
        tracked separately so callers can warn the user.
        """
        if repo_owner is None:
            repo_owner = self.username

        api_url = f"{self.base_url}/repos/{repo_owner}/{repo_name}/contents/.gitmodules"
        response = self._get(api_url)

        own_submodules: List[str] = []
        external_submodules: List[str] = []

        if response.status_code == 200:
            content = response.json()
            try:
                gitmodules_content = base64.b64decode(content["content"]).decode("utf-8")
            except Exception:
                return own_submodules, external_submodules

            for line in gitmodules_content.splitlines():
                line = line.strip()
                if line.startswith("url"):
                    # Handle both "url = ..." and "url=..."
                    _, _, raw_url = line.partition("=")
                    sub_url = raw_url.strip().rstrip("/")
                    sub_repo = sub_url.split("/")[-1].removesuffix(".git")

                    if self.username.lower() in sub_url.lower() or repo_owner.lower() in sub_url.lower():
                        own_submodules.append(sub_repo)
                    else:
                        external_submodules.append(sub_repo)

        return own_submodules, external_submodules

    # ------------------------------------------------------------------
    # Analysis
    # ------------------------------------------------------------------

    def analyze_relationships(self) -> Dict:
        """
        Scan all repos concurrently and build the full dependency graph.

        Returns a dict with keys:
            roots, dependencies, external_dependencies, all_repos, submodules,
            skipped_external, reverse_dependencies
        """
        print(f"Scanning repositories for @{self.username} …")
        repos = self.get_all_repos()
        print(f"Found {len(repos)} repositories\n")

        dependencies: Dict[str, List[str]] = {}       # repo → own submodule names
        external_deps: Dict[str, List[str]] = {}       # repo → external submodule names
        all_repos: Set[str] = set()
        submodules_set: Set[str] = set()

        def _check_repo(repo: Dict) -> Tuple[str, str, List[str], List[str]]:
            name = repo["name"]
            owner = repo["owner"]["login"]
            own, ext = self.get_submodules(name, owner)
            return name, owner, own, ext

        print("Checking for submodules (parallel) …")
        with ThreadPoolExecutor(max_workers=self.max_workers) as pool:
            futures = {pool.submit(_check_repo, r): r for r in repos}
            for future in as_completed(futures):
                repo_name, _, own, ext = future.result()
                all_repos.add(repo_name)
                print(f"  ✓ {repo_name}" + (f" → {own}" if own else "") + (f"  [external: {ext}]" if ext else ""))
                if own:
                    dependencies[repo_name] = own
                    submodules_set.update(own)
                if ext:
                    external_deps[repo_name] = ext

        # Warn once about external submodules that were excluded from the tree
        skipped = {repo: mods for repo, mods in external_deps.items()}
        if skipped:
            print(
                f"\n⚠  {sum(len(v) for v in skipped.values())} external submodule(s) "
                f"were detected but excluded from the dependency tree "
                f"(they belong to other GitHub accounts):"
            )
            for repo, mods in skipped.items():
                print(f"   • {repo}: {', '.join(mods)}")

        root_repos = sorted(all_repos - submodules_set)

        print(f"\n✓ {len(root_repos)} root repositories")
        print(f"✓ {len(submodules_set)} submodule repositories")

        # Build reverse dependency map here so it's always in the analysis dict
        # (export_to_json previously mutated the dict in-place as a side-effect)
        reverse_deps = self._build_reverse_dependencies(dependencies)

        return {
            "roots": root_repos,
            "dependencies": dependencies,
            "external_dependencies": external_deps,
            "all_repos": sorted(all_repos),
            "submodules": sorted(submodules_set),
            "skipped_external": skipped,
            "reverse_dependencies": reverse_deps,
        }

    # ------------------------------------------------------------------
    # Reverse deps (pure helper — no mutation)
    # ------------------------------------------------------------------

    def _build_reverse_dependencies(self, dependencies: Dict[str, List[str]]) -> Dict[str, List[str]]:
        """Return a mapping child → [parents] from a dependencies map."""
        reverse: Dict[str, List[str]] = defaultdict(list)
        for parent, children in dependencies.items():
            for child in children:
                reverse[child].append(parent)
        return dict(reverse)

    def get_reverse_dependencies(self, analysis: Dict) -> Dict[str, List[str]]:
        """Public accessor — reads from the pre-computed field in analysis."""
        return analysis.get("reverse_dependencies", {})

    # ------------------------------------------------------------------
    # Depth calculation (now actually correct and used)
    # ------------------------------------------------------------------

    def get_dependency_depth(self, repo: str, dependencies: Dict) -> int:
        """
        Return the maximum dependency chain length rooted at *repo*.

        A repo with no submodules has depth 0.
        A repo whose only submodule has no further submodules has depth 1.

        The visited set is passed by value (copy) at each branch so that
        diamond-shaped dependency graphs (A→C, B→C) are traversed fully
        in every branch rather than being silently cut short.
        """
        return self._depth_recursive(repo, dependencies, set())

    def _depth_recursive(self, repo: str, dependencies: Dict, visited: Set) -> int:
        if repo in visited or repo not in dependencies:
            return 0
        visited = visited | {repo}   # copy — do NOT mutate the caller's set
        return 1 + max(
            (self._depth_recursive(sub, dependencies, visited) for sub in dependencies[repo]),
            default=0,
        )

    # ------------------------------------------------------------------
    # Terminal output
    # ------------------------------------------------------------------

    def print_relationships(self, analysis: Dict):
        """Print the full dependency tree to stdout."""
        deps = analysis["dependencies"]
        rev = analysis["reverse_dependencies"]

        print("\n" + "=" * 70)
        print("REPOSITORY DEPENDENCY ANALYSIS")
        print("=" * 70)
        print(f"\nTotal Repositories  : {len(analysis['all_repos'])}")
        print(f"Root Repositories   : {len(analysis['roots'])}")
        print(f"Submodule Repos     : {len(analysis['submodules'])}")
        print(f"Repos with submodules: {len(deps)}")

        print("\n" + "-" * 70)
        print("ROOT REPOSITORIES AND THEIR DEPENDENCIES:")
        print("-" * 70)

        for root in analysis["roots"]:
            depth = self.get_dependency_depth(root, deps)
            depth_tag = f"  (depth {depth})" if depth > 0 else ""
            print(f"\n📦 {root}{depth_tag}")
            if root in deps:
                self._print_tree(root, deps, "")
            else:
                print("   └── (no submodules)")

    def _print_tree(self, repo: str, dependencies: Dict, prefix: str, visited: Set = None):
        """
        Recursively print the dependency tree.

        visited tracks repos within *this branch only* (copy-on-recurse),
        so shared submodules are printed in every branch they appear in.
        A cycle guard still applies: if the same repo appears twice in a
        single root-to-leaf path we stop and mark it with ↻.
        """
        if visited is None:
            visited = set()

        if repo not in dependencies:
            return

        for i, sub in enumerate(dependencies[repo]):
            is_last = i == len(dependencies[repo]) - 1
            connector = "└──" if is_last else "├──"

            if sub in visited:
                print(f"{prefix}   {connector} {sub}  ↻ (cycle)")
                continue

            print(f"{prefix}   {connector} {sub}")
            new_prefix = prefix + ("      " if is_last else "   │  ")
            self._print_tree(sub, dependencies, new_prefix, visited | {repo})

    def print_summary(self, analysis: Dict):
        """Print a concise summary table."""
        deps = analysis["dependencies"]
        rev  = analysis["reverse_dependencies"]

        print("\n" + "=" * 70)
        print("DEPENDENCY SUMMARY")
        print("=" * 70)

        if rev:
            print("\n📊 Most Depended Upon (used as submodules by others):")
            for repo, parents in sorted(rev.items(), key=lambda x: len(x[1]), reverse=True)[:10]:
                print(f"   • {repo}: used by {len(parents)} repo(s)")
                for p in parents:
                    print(f"      - {p}")

        if deps:
            print("\n🔧 Most Complex (most submodules):")
            for repo, subs in sorted(deps.items(), key=lambda x: len(x[1]), reverse=True)[:10]:
                depth = self.get_dependency_depth(repo, deps)
                print(f"   • {repo}: {len(subs)} submodule(s), max depth {depth}")

        if analysis.get("skipped_external"):
            print("\n⚠  External submodules excluded from tree:")
            for repo, mods in analysis["skipped_external"].items():
                print(f"   • {repo} → {', '.join(mods)}")

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def export_to_json(self, analysis: Dict, filename: str = None) -> str:
        """
        Export analysis to JSON.

        No longer mutates *analysis* — works on a shallow copy.
        Output filename uses the <username>_repo_structure convention.
        """
        if filename is None:
            filename = f"{self.username}_repo_structure.json"

        # Build export dict without touching the original analysis dict
        export_data = dict(analysis)   # shallow copy is enough (lists aren't modified)

        with open(filename, "w", encoding="utf-8") as f:
            json.dump(export_data, f, indent=2)

        print(f"\n📄 JSON exported to: {filename}")
        return filename

    def export_to_markdown(self, analysis: Dict, filename: str = None) -> str:
        """
        Export a human-readable Markdown report.
        Output filename uses the <username>_repo_structure convention.
        """
        if filename is None:
            filename = f"{self.username}_repo_structure.md"

        deps = analysis["dependencies"]
        rev  = analysis["reverse_dependencies"]

        sorted_roots = sorted(
            analysis["roots"],
            key=lambda r: (len(deps.get(r, [])), self.get_dependency_depth(r, deps)),
            reverse=True,
        )

        with open(filename, "w", encoding="utf-8") as f:
            f.write(f"# Repository Structure: {self.username}\n\n")
            f.write("## Overview\n\n")
            f.write(f"| Metric | Count |\n|---|---|\n")
            f.write(f"| Total repositories | {len(analysis['all_repos'])} |\n")
            f.write(f"| Root repositories | {len(analysis['roots'])} |\n")
            f.write(f"| Submodule repositories | {len(analysis['submodules'])} |\n")
            f.write(f"| Repos with submodules | {len(deps)} |\n\n")

            if analysis.get("skipped_external"):
                f.write("## ⚠ External Submodules (excluded from tree)\n\n")
                f.write("These submodules point to repositories outside this account "
                        "and are not included in the dependency tree.\n\n")
                for repo, mods in analysis["skipped_external"].items():
                    f.write(f"- **{repo}**: {', '.join(mods)}\n")
                f.write("\n")

            f.write("## Root Repositories and Dependencies\n\n")
            f.write("*Sorted by complexity (submodule count + depth)*\n\n")

            for root in sorted_roots:
                sub_count = len(deps.get(root, []))
                depth = self.get_dependency_depth(root, deps)
                header_extra = f" — {sub_count} submodule(s), depth {depth}" if sub_count else ""
                f.write(f"### 📦 {root}{header_extra}\n\n")
                if root in deps:
                    f.write("**Dependency tree:**\n\n")
                    lines: List[str] = []
                    self._collect_markdown_tree(root, deps, "", set(), lines)
                    f.write("```\n" + "\n".join(lines) + "\n```\n\n")
                else:
                    f.write("*No submodules*\n\n")

            if rev:
                f.write("## Most Depended Upon Repositories\n\n")
                for repo, parents in sorted(rev.items(), key=lambda x: len(x[1]), reverse=True):
                    f.write(f"### {repo}\n\nUsed by **{len(parents)}** repo(s):\n\n")
                    for p in parents:
                        f.write(f"- {p}\n")
                    f.write("\n")

            if deps:
                f.write("## Most Complex Repositories\n\n")
                for repo, subs in sorted(deps.items(), key=lambda x: len(x[1]), reverse=True):
                    depth = self.get_dependency_depth(repo, deps)
                    f.write(f"### {repo}\n\n"
                            f"**{len(subs)}** submodule(s), max chain depth **{depth}**:\n\n")
                    for sub in subs:
                        f.write(f"- {sub}\n")
                    f.write("\n")

            f.write("## Complete Repository List\n\n### Root Repositories\n\n")
            for repo in sorted_roots:
                n = len(deps.get(repo, []))
                if n:
                    f.write(f"- **{repo}** ({n} submodule(s))\n")
                else:
                    f.write(f"- {repo}\n")

            if analysis["submodules"]:
                f.write("\n### Submodule Repositories\n\n")
                for repo in analysis["submodules"]:
                    n = len(rev.get(repo, []))
                    f.write(f"- **{repo}** (used by {n} repo(s))\n")

        print(f"📄 Markdown exported to: {filename}")
        return filename

    def _collect_markdown_tree(
        self,
        repo: str,
        dependencies: Dict,
        prefix: str,
        visited: Set,
        lines: List[str],
    ):
        """
        Collect tree lines into *lines* list.

        Uses copy-on-recurse for visited (same fix as _print_tree) so shared
        submodules appear in every branch, while cycle paths are marked ↻.
        """
        if repo not in dependencies:
            return

        for i, sub in enumerate(dependencies[repo]):
            is_last = i == len(dependencies[repo]) - 1
            connector = "└──" if is_last else "├──"

            if sub in visited:
                lines.append(f"{prefix}{connector} {sub}  ↻ (cycle)")
                continue

            lines.append(f"{prefix}{connector} {sub}")
            new_prefix = prefix + ("    " if is_last else "│   ")
            self._collect_markdown_tree(sub, dependencies, new_prefix, visited | {repo}, lines)


# ----------------------------------------------------------------------
# CLI entry point
# ----------------------------------------------------------------------

def main():
    print("GitHub Repository Structure Analyzer")
    print("=" * 70)

    username = input("Enter GitHub username: ").strip()
    if not username:
        print("Username cannot be empty.")
        return

    print("\nOptional: Enter a GitHub Personal Access Token")
    print("(Press Enter to skip — only public repos will be scanned, 60 req/hr limit)")
    token = input("Token: ").strip() or None

    analyzer = RepoRelationshipAnalyzer(username, token)
    analysis = analyzer.analyze_relationships()

    analyzer.print_relationships(analysis)
    analyzer.print_summary(analysis)

    analyzer.export_to_json(analysis)
    analyzer.export_to_markdown(analysis)

    print("\n✅ Analysis complete!")


if __name__ == "__main__":
    main()
