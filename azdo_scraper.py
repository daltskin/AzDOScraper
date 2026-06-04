#!/usr/bin/env python3
"""
Azure DevOps Artifact Scraper
Searches all Azure DevOps artefacts (repos, work items, pipelines, etc.) for specified keywords.
"""

import asyncio
import html
import re
import sys
from typing import List, Dict, Any, Optional
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import quote

from azure.devops.connection import Connection
from azure.devops.v7_1.git import GitClient
from azure.devops.v7_1.git.models import GitVersionDescriptor, GitQueryCommitsCriteria
from azure.devops.v7_1.work_item_tracking import WorkItemTrackingClient
from azure.devops.v7_1.pipelines import PipelinesClient
from azure.devops.v7_1.build import BuildClient
from azure.devops.v7_1.wiki import WikiClient
from azure.devops.v7_1.search import SearchClient
from azure.devops.v7_1.search.models import CodeSearchRequest
from msrest.authentication import BasicAuthentication


@dataclass
class SearchResult:
    """Represents a single search result"""

    type: str
    name: str
    project: str
    url: str
    matches: List[str]
    details: Dict[str, Any]
    # Line numbers where keywords were found
    line_numbers: Optional[List[int]] = None
    # Actual lines where keywords were found (for work items)
    matching_lines: Optional[List[str]] = None
    author: Optional[str] = None  # Author/creator of the item
    # Per-keyword line numbers mapping: keyword -> list of line numbers
    keyword_lines: Optional[Dict[str, List[int]]] = None


class AzureDevOpsSearcher:
    """Main class for searching Azure DevOps artefacts"""

    def __init__(
        self,
        organization_url: str,
        project: str,
        pat: str,
        case_sensitive: bool = False,
        debug: bool = False,
        all_branches: bool = False,
        whole_word_only: bool = False,
    ):
        """
        Initialize the searcher

        Args:
            organization_url: Azure DevOps organization URL (e.g., https://dev.azure.com/myorg)
            project: Project name
            pat: Personal Access Token
            case_sensitive: Whether to perform case-sensitive search (default: False)
            debug: Whether to enable debug logging (default: False)
            all_branches: Whether to search all branches in repositories (default: False)
            whole_word_only: Whether to match whole words only, not substrings (default: False)
        """
        self.organization_url = organization_url
        self.project = project
        self.pat = pat
        self.case_sensitive = case_sensitive
        self.debug = debug
        self.all_branches = all_branches
        self.whole_word_only = whole_word_only

        # Create connection
        credentials = BasicAuthentication("", pat)
        self.connection = Connection(base_url=organization_url, creds=credentials)

        # Initialize clients
        self.git_client: GitClient = self.connection.clients.get_git_client()
        self.work_item_client: WorkItemTrackingClient = self.connection.clients.get_work_item_tracking_client()
        self.build_client: BuildClient = self.connection.clients.get_build_client()
        self.pipelines_client: PipelinesClient = self.connection.clients.get_pipelines_client()
        self.wiki_client: WikiClient = self.connection.clients.get_wiki_client()
        self.search_client: SearchClient = self.connection.clients_v7_1.get_search_client()

        self.results: Dict[str, List[SearchResult]] = defaultdict(list)

        # Scan statistics for summary reporting
        self.scan_stats: Dict[str, Any] = {
            # list of {"name": str, "branches_searched": int}
            "repositories": [],
            "wikis": [],  # list of {"name": str, "type": str}
            "work_items_scanned": 0,
            "work_items_with_matches": 0,
            # keyword -> count of items containing it
            "keyword_match_counts": defaultdict(int),
        }

        # Timing information
        self.scan_start_time = None
        self.scan_end_time = None

    def _contains_keyword(self, text: str, keyword: str) -> bool:
        """
        Check if text contains keyword, respecting case sensitivity and whole word settings

        Args:
            text: The text to search in
            keyword: The keyword to search for

        Returns:
            True if keyword is found in text, False otherwise
        """
        # Split the keyword into words. Multi-word phrases (e.g. "Jumping Jack
        # Flash") only count as a match when the words appear consecutively and in
        # order, allowing any run of whitespace between them.
        keyword_words = keyword.split()
        is_multi_word = len(keyword_words) > 1

        if self.whole_word_only or is_multi_word:
            # Sanitize HTML markup to avoid false positives from tags splitting words
            search_text = re.sub(r"<[^>]+>", "", text) if "<" in text and ">" in text else text
            if "&" in search_text:
                search_text = html.unescape(search_text)

            flags = 0 if self.case_sensitive else re.IGNORECASE

            if is_multi_word:
                # Require the words consecutively and in order. Word boundaries are
                # only enforced at the ends when whole-word matching is requested.
                phrase = r"\s+".join(re.escape(word) for word in keyword_words)
                pattern = (r"\b" + phrase + r"\b") if self.whole_word_only else phrase
                return re.search(pattern, search_text, flags) is not None

            # Single-word whole-word match
            pattern = r"\b" + re.escape(keyword) + r"\b"

            # Find all potential matches
            matches = re.finditer(pattern, search_text, flags)

            for match in matches:
                start, end = match.span()

                # Look for context that suggests this is part of an identifier
                before_context = search_text[max(0, start - 3) : start]
                after_context = search_text[end : min(len(search_text), end + 3)]

                # If keyword is surrounded by hex digits and hyphens, likely a GUID
                hex_and_hyphen = r"^[0-9A-Fa-f\-]*$"
                if (
                    before_context
                    and re.match(hex_and_hyphen, before_context)
                    and after_context
                    and re.match(hex_and_hyphen, after_context)
                ):
                    continue

                # Valid whole word match found
                return True

            return False
        else:
            # Simple substring matching for single-word keywords
            if self.case_sensitive:
                return keyword in text
            return keyword.lower() in text.lower()

    def _find_keyword_line_numbers(self, text: str, keywords: List[str]) -> List[int]:
        """
        Find line numbers where keywords appear in text

        Args:
            text: The text to search in
            keywords: List of keywords to search for

        Returns:
            List of line numbers (1-based) where keywords were found
        """
        if not text:
            return []

        lines = text.split("\n")
        line_numbers = []

        for line_num, line in enumerate(lines, 1):
            for keyword in keywords:
                if self._contains_keyword(line, keyword):
                    line_numbers.append(line_num)
                    break  # Don't add same line number multiple times

        return line_numbers

    def _find_keyword_line_numbers_by_keyword(self, text: str, keywords: List[str]) -> Dict[str, List[int]]:
        """
        Find line numbers per keyword where each keyword appears in text

        Args:
            text: The text to search in
            keywords: List of keywords to search for

        Returns:
            Dict mapping each keyword to list of line numbers (1-based) where it was found
        """
        if not text:
            return {}

        lines = text.split("\n")
        keyword_lines: Dict[str, List[int]] = {}

        for line_num, line in enumerate(lines, 1):
            for keyword in keywords:
                if self._contains_keyword(line, keyword):
                    if keyword not in keyword_lines:
                        keyword_lines[keyword] = []
                    keyword_lines[keyword].append(line_num)

        return keyword_lines

    def _find_matching_lines(self, text: str, keywords: List[str]) -> List[str]:
        """
        Find actual line content where keywords appear in text, showing context around matches

        Args:
            text: The text to search in
            keywords: List of keywords to search for

        Returns:
            List of line content showing context around keyword matches, with duplicates removed
        """
        if not text:
            return []

        lines = text.split("\n")
        matching_lines = []

        for line in lines:
            if line.strip():  # Skip empty lines
                for keyword in keywords:
                    if self._contains_keyword(line, keyword):
                        # Find the position of the keyword in the line to show context around it
                        display_line = self._get_keyword_context(line, keyword)

                        if display_line not in matching_lines:
                            matching_lines.append(display_line)
                        break  # Don't process same line multiple times

        return matching_lines

    def _get_keyword_context(self, line: str, keyword: str, context_chars: int = 50) -> str:
        """
        Extract context around keyword match to show where the match occurred

        Args:
            line: The line containing the keyword
            keyword: The keyword to find context for
            context_chars: Number of characters to show before and after the keyword

        Returns:
            String showing context around the keyword match
        """
        if not line or not keyword:
            return line

        # Find the keyword position (case-insensitive search for position)
        search_line = line if self.case_sensitive else line.lower()
        search_keyword = keyword if self.case_sensitive else keyword.lower()

        if self.whole_word_only:
            flags = 0 if self.case_sensitive else re.IGNORECASE
            pattern = r"\b" + re.escape(keyword) + r"\b"
            match = re.search(pattern, line, flags)
            if match:
                start_pos = match.start()
                end_pos = match.end()
            else:
                return line[:100] + "..." if len(line) > 100 else line
        else:
            start_pos = search_line.find(search_keyword)
            if start_pos == -1:
                return line[:100] + "..." if len(line) > 100 else line
            end_pos = start_pos + len(keyword)

        # Calculate context window
        context_start = max(0, start_pos - context_chars)
        context_end = min(len(line), end_pos + context_chars)

        # Extract the context
        context = line[context_start:context_end]

        # Add ellipsis if we truncated
        prefix = "..." if context_start > 0 else ""
        suffix = "..." if context_end < len(line) else ""

        return f"{prefix}{context}{suffix}"

    def _check_search_api_available(self) -> bool:
        """
        Check if Azure DevOps Search API is available for this organization.
        Returns True if available, False otherwise.
        """
        try:
            # Try to make a minimal search request to test if Search API is enabled
            request = CodeSearchRequest(search_text="test", top=1, skip=0, filters={"Project": [self.project]})

            # If this succeeds without error, Search API is available
            self.search_client.fetch_code_search_results(request)
            return True
        except Exception:
            return False

    async def _search_code_with_search_api(self, keywords: List[str], progress_callback=None) -> bool:
        """
        Search code using Azure DevOps Search API (if available).
        Returns True if successful, False if Search API not available or fails.
        """
        if progress_callback:
            progress_callback("Attempting to use Azure DevOps Search API...")

        try:
            for keyword in keywords:
                if progress_callback:
                    progress_callback(f"  Searching for '{keyword}' via Search API...")

                # Build search query
                # Note: Azure DevOps Search API is case-insensitive by default and doesn't
                # support true case-sensitive searching. If case_sensitive is True, we'll
                # need to post-filter results by fetching file content and checking manually.
                search_query = keyword

                # Create search request using SDK model
                request = CodeSearchRequest(
                    search_text=search_query,
                    top=1000,  # Max results per request
                    skip=0,
                    filters={"Project": [self.project]},
                )

                # Execute search using SearchClient
                response = self.search_client.fetch_code_search_results(request)

                if not response or not response.results:
                    if progress_callback:
                        progress_callback(f"  No results found for '{keyword}'")
                    continue

                results = response.results

                if progress_callback:
                    progress_callback(
                        f"  Found {len(results)} results via Search API"
                        + (" (will filter for case-sensitive match)" if self.case_sensitive else "")
                    )

                # Process results
                for result in results:
                    try:
                        # Convert all values to strings to handle potential bytes objects
                        repository_name = (
                            str(result.repository.name) if result.repository and result.repository.name else "Unknown"
                        )
                        project_name = (
                            str(result.project.name) if result.project and result.project.name else self.project
                        )
                        file_path = str(result.path) if result.path else ""

                        # Extract branch name from version object
                        branch = ""
                        if result.versions and len(result.versions) > 0:
                            version_obj = result.versions[0]
                            if hasattr(version_obj, "branch_name"):
                                branch = str(version_obj.branch_name)
                            else:
                                branch = str(version_obj)

                        # If case-sensitive search is enabled, verify the match by checking file content
                        # Azure DevOps Search API is case-insensitive, so we need to manually verify
                        if self.case_sensitive:
                            try:
                                # Get the repository object to fetch file content
                                repositories = self.git_client.get_repositories(project=project_name)
                                repo = next((r for r in repositories if r.name == repository_name), None)

                                if repo:
                                    # Create version descriptor for the branch
                                    from azure.devops.v7_1.git.models import GitVersionDescriptor

                                    version_descriptor = GitVersionDescriptor(version=branch, version_type="branch")

                                    # Get file content
                                    content_stream = self.git_client.get_item_text(
                                        repository_id=repo.id,
                                        path=file_path,
                                        project=project_name,
                                        version_descriptor=version_descriptor,
                                    )

                                    if content_stream:
                                        # Read content from iterator
                                        content_bytes = b"".join(content_stream)
                                        content = content_bytes.decode("utf-8", errors="ignore")

                                        # Check if keyword exists with exact case
                                        if keyword not in content:
                                            # Case-sensitive match failed, skip this result
                                            continue
                                else:
                                    # Couldn't find repository, skip this result
                                    continue
                            except Exception:
                                # If we can't verify, skip this result to be safe
                                continue

                        # Build URL to the file
                        if branch and file_path:
                            file_url = (
                                f"{self.organization_url}/{quote(project_name)}/_git/{quote(repository_name)}"
                                f"?path={quote(file_path)}&version=GB{quote(branch)}"
                            )
                        else:
                            file_url = (
                                f"{self.organization_url}/{quote(project_name)}/_git/{quote(repository_name)}"
                                f"?path={quote(file_path)}"
                            )

                        # Check if we already have this result
                        existing = any(
                            r.url == file_url and r.type == "RepositoryFile" for r in self.results["RepositoryFile"]
                        )

                        if not existing:
                            # Try to get line numbers and author info
                            line_numbers = []
                            per_keyword_lines = {}
                            file_matching_lines = []
                            author_info = None
                            content_fetched = False
                            keyword_in_content = False

                            try:
                                # Get the repository object to fetch more details
                                repositories = self.git_client.get_repositories(project=project_name)
                                repo = next((r for r in repositories if r.name == repository_name), None)

                                if repo:
                                    # Get file content to find line numbers
                                    content_stream = self.git_client.get_item_text(
                                        repository_id=repo.id,
                                        path=file_path,
                                        project=project_name,
                                    )
                                    if content_stream:
                                        content_bytes = b"".join(content_stream)
                                        content = content_bytes.decode("utf-8", errors="ignore")
                                        content_fetched = True
                                        keyword_in_content = self._contains_keyword(content, keyword)
                                        line_numbers = self._find_keyword_line_numbers(content, [keyword])
                                        per_keyword_lines = self._find_keyword_line_numbers_by_keyword(
                                            content, [keyword]
                                        )
                                        file_matching_lines = self._find_matching_lines(content, [keyword])

                                    # Get author info from latest commit for this file
                                    commits = self.git_client.get_commits(
                                        repository_id=repo.id,
                                        search_criteria={"item_path": file_path, "top": 1},
                                        project=project_name,
                                    )
                                    if commits and len(commits) > 0:
                                        author_info = commits[0].author.name if commits[0].author else None
                            except Exception:
                                # If we can't get line numbers or author, continue without them
                                pass

                            # The Search API tokenises queries, so a multi-word phrase can be
                            # reported as a match even when the words are not consecutive. If we
                            # fetched the file content and the phrase is not actually present in
                            # order, drop this result to avoid false positives without line numbers.
                            if len(keyword.split()) > 1 and content_fetched and not keyword_in_content:
                                continue

                            search_result = SearchResult(
                                type="RepositoryFile",
                                name=f"{repository_name}: {file_path}",
                                project=project_name,
                                url=file_url,
                                matches=[keyword],
                                details={
                                    "repository_name": repository_name,
                                    "file_path": file_path,
                                    "branch": branch or "default",
                                    "search_method": "Azure DevOps Search API",
                                },
                                line_numbers=line_numbers if line_numbers else None,
                                matching_lines=file_matching_lines if file_matching_lines else None,
                                author=author_info,
                                keyword_lines=per_keyword_lines if per_keyword_lines else None,
                            )
                            self.results["RepositoryFile"].append(search_result)
                        else:
                            # Add keyword to existing result and merge line numbers
                            for r in self.results["RepositoryFile"]:
                                if r.url == file_url and keyword not in r.matches:
                                    # Merge per-keyword line numbers and matching lines
                                    try:
                                        repositories = self.git_client.get_repositories(project=project_name)
                                        repo = next((rp for rp in repositories if rp.name == repository_name), None)
                                        content = None
                                        if repo:
                                            content_stream = self.git_client.get_item_text(
                                                repository_id=repo.id,
                                                path=file_path,
                                                project=project_name,
                                            )
                                            if content_stream:
                                                content_bytes = b"".join(content_stream)
                                                content = content_bytes.decode("utf-8", errors="ignore")

                                        # Skip tokenised multi-word matches that are not actually
                                        # present consecutively and in order in the file content.
                                        if (
                                            content is not None
                                            and len(keyword.split()) > 1
                                            and not self._contains_keyword(content, keyword)
                                        ):
                                            continue

                                        r.matches.append(keyword)

                                        if content is not None:
                                            kw_lines = self._find_keyword_line_numbers_by_keyword(content, [keyword])
                                            if kw_lines:
                                                if r.keyword_lines is None:
                                                    r.keyword_lines = {}
                                                r.keyword_lines.update(kw_lines)
                                            new_line_nums = self._find_keyword_line_numbers(content, [keyword])
                                            if new_line_nums:
                                                if r.line_numbers is None:
                                                    r.line_numbers = []
                                                r.line_numbers = sorted(set(r.line_numbers + new_line_nums))
                                            new_matching = self._find_matching_lines(content, [keyword])
                                            if new_matching:
                                                if r.matching_lines is None:
                                                    r.matching_lines = []
                                                for ml in new_matching:
                                                    if ml not in r.matching_lines:
                                                        r.matching_lines.append(ml)
                                    except Exception:
                                        pass

                    except Exception as e:
                        if progress_callback:
                            progress_callback(f"  Warning: Error processing Search API result: {str(e)}")
                        continue

            if progress_callback:
                progress_callback("✓ Search API completed successfully")
            return True

        except Exception as e:
            if progress_callback:
                progress_callback(f"Search API error: {str(e)}, falling back to direct file search")
            return False

    async def search_repositories(self, keywords: List[str], progress_callback=None):
        """Search all Git repositories for keywords in file names and content"""
        if progress_callback:
            progress_callback("Searching Git repositories...")

        # Try Azure DevOps Search API first (if available)
        if self._check_search_api_available():
            if progress_callback:
                progress_callback("✓ Azure DevOps Search API is available - using for faster search")

            search_api_success = await self._search_code_with_search_api(keywords, progress_callback)

            if search_api_success:
                # Track repo stats from Search API results
                try:
                    repositories = self.git_client.get_repositories(project=self.project)
                    for repo in repositories:
                        branch_count = 1
                        if self.all_branches:
                            try:
                                branches = self.git_client.get_branches(repository_id=repo.id, project=self.project)
                                branch_count = len(branches) if branches else 1
                            except Exception:
                                pass
                        self.scan_stats["repositories"].append(
                            {
                                "name": repo.name,
                                "branches_searched": branch_count,
                            }
                        )
                except Exception:
                    pass

                if progress_callback:
                    progress_callback("Search completed using Azure DevOps Search API")
                return

            if progress_callback:
                progress_callback("Falling back to direct repository file search...")

        if not self._check_search_api_available() and progress_callback:
            progress_callback(
                "Azure DevOps Search API not available - using direct file search "
                "(consider enabling Search API for better performance)"
            )

        # Fallback to direct repository search
        try:
            repositories = self.git_client.get_repositories(project=self.project)

            for idx, repo in enumerate(repositories):
                if progress_callback:
                    progress_callback(f"Searching repository {idx + 1}/{len(repositories)}: {repo.name}")

                try:
                    # Simple branch class for fallback
                    class SimpleBranch:
                        def __init__(self, name):
                            self.name = name

                    # Determine which branches to search
                    if self.all_branches:
                        # Get all branches for this repository
                        try:
                            branches = self.git_client.get_branches(repository_id=repo.id, project=self.project)
                            if self.debug and progress_callback:
                                progress_callback(f"  Found {len(branches)} branches in {repo.name}")
                        except Exception as e:
                            # If we can't get branches, fall back to default branch
                            if self.debug and progress_callback:
                                progress_callback(f"  Could not get branches via API: {str(e)}")
                            branches = []
                            if repo.default_branch:
                                branches = [SimpleBranch(repo.default_branch)]

                        # If no branches found, try default branch
                        if not branches:
                            default_branch = repo.default_branch or "refs/heads/main"
                            branches = [SimpleBranch(default_branch)]
                    else:
                        # Only search default branch
                        default_branch = repo.default_branch or "refs/heads/main"
                        branches = [SimpleBranch(default_branch)]
                        if self.debug and progress_callback:
                            progress_callback(f"  Searching default branch only: {default_branch}")

                    # Search through all branches
                    for branch in branches:
                        branch_name = branch.name.replace("refs/heads/", "")

                        # Only show branch message if searching all branches or in debug mode
                        if (self.all_branches or self.debug) and progress_callback:
                            progress_callback(f"  → Searching branch: {branch_name}")

                        # Create version descriptor (version_type: "branch", "tag", or "commit")
                        version_descriptor = GitVersionDescriptor(version=branch_name, version_type="branch")

                        # Get all items (files and folders) in the repository
                        try:
                            if self.debug and progress_callback:
                                progress_callback(f"    Attempting to get items from branch {branch_name}...")

                            items = self.git_client.get_items(
                                repository_id=repo.id,
                                project=self.project,
                                version_descriptor=version_descriptor,
                                recursion_level="Full",  # Get all files recursively
                            )

                            if self.debug and progress_callback:
                                progress_callback(f"    Found {len(items)} total items in branch {branch_name}")

                            if self.debug and progress_callback:
                                progress_callback(f"    Found {len(items)} total items in branch {branch_name}")

                            # Search through files
                            for item in items:
                                if item.git_object_type == "blob":  # It's a file
                                    if self.debug and progress_callback:
                                        progress_callback(f"    🔍 Checking file: {item.path}")

                                    matching_keywords = []

                                    # Check if filename contains keywords
                                    for keyword in keywords:
                                        if self._contains_keyword(item.path, keyword):
                                            matching_keywords.append(keyword)

                                    # Also check file content for text files (optional, can be expensive)
                                    # Limit content search to reasonable file types
                                    if not matching_keywords and item.path:
                                        searchable_extensions = [
                                            ".txt",
                                            ".md",
                                            ".py",
                                            ".js",
                                            ".ts",
                                            ".java",
                                            ".cs",
                                            ".cpp",
                                            ".c",
                                            ".h",
                                            ".json",
                                            ".xml",
                                            ".yaml",
                                            ".yml",
                                            ".sh",
                                            ".bat",
                                            ".ps1",
                                            ".sql",
                                            ".html",
                                            ".css",
                                            ".go",
                                            ".rb",
                                            ".php",
                                        ]
                                        if any(item.path.lower().endswith(ext) for ext in searchable_extensions):
                                            try:
                                                # Get file content
                                                content_stream = self.git_client.get_item_text(
                                                    repository_id=repo.id,
                                                    path=item.path,
                                                    project=self.project,
                                                    version_descriptor=version_descriptor,
                                                )
                                                if content_stream:
                                                    content = content_stream.read()
                                                    if isinstance(content, bytes):
                                                        content = content.decode("utf-8", errors="ignore")

                                                    # Check content for keywords
                                                    for keyword in keywords:
                                                        if self._contains_keyword(content, keyword):
                                                            matching_keywords.append(keyword)
                                            except Exception:
                                                # Skip files that can't be read
                                                pass

                                    if matching_keywords:
                                        # If we found keywords, collect line numbers and author info
                                        line_numbers = []
                                        per_keyword_lines = {}
                                        file_matching_lines = []
                                        author_info = None

                                        # Try to get line numbers and matching lines if we have content
                                        try:
                                            if "content" in locals() and content and isinstance(content, str):
                                                line_numbers = self._find_keyword_line_numbers(
                                                    content, matching_keywords
                                                )
                                                per_keyword_lines = self._find_keyword_line_numbers_by_keyword(
                                                    content, matching_keywords
                                                )
                                                file_matching_lines = self._find_matching_lines(
                                                    content, matching_keywords
                                                )
                                        except Exception:
                                            pass

                                        # Get author info from latest commit for this file
                                        try:
                                            commits = self.git_client.get_commits(
                                                repository_id=repo.id,
                                                search_criteria={"item_path": item.path, "top": 1},
                                                project=self.project,
                                            )
                                            if commits and len(commits) > 0:
                                                author_info = commits[0].author.name if commits[0].author else None
                                        except Exception:
                                            pass

                                        # Create direct link to the file
                                        # URL encode components that might contain spaces
                                        file_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_git/{quote(repo.name)}"
                                            f"?path={quote(item.path)}&version=GB{quote(branch_name)}"
                                        )

                                        result = SearchResult(
                                            type="RepositoryFile",
                                            name=f"{repo.name}: {item.path}",
                                            project=self.project,
                                            url=file_url,
                                            matches=list(set(matching_keywords)),
                                            details={
                                                "repository_id": repo.id,
                                                "repository_name": repo.name,
                                                "file_path": item.path,
                                                "branch": branch_name,
                                            },
                                            line_numbers=line_numbers if line_numbers else None,
                                            matching_lines=file_matching_lines if file_matching_lines else None,
                                            author=author_info,
                                            keyword_lines=per_keyword_lines if per_keyword_lines else None,
                                        )
                                        self.results["RepositoryFile"].append(result)

                        except Exception as e:
                            if progress_callback:
                                progress_callback(
                                    f"Warning: Could not search branch {branch_name} in {repo.name}: {str(e)}"
                                )

                    # Track repo scan statistics
                    self.scan_stats["repositories"].append(
                        {
                            "name": repo.name,
                            "branches_searched": len(branches),
                        }
                    )

                except Exception as e:
                    if progress_callback:
                        progress_callback(f"Warning: Error searching repo {repo.name}: {str(e)}")

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching repositories: {str(e)}")

    async def search_commit_history(self, keywords: List[str], progress_callback=None):
        """Search Git commit history for keywords in commit messages and changes"""
        if progress_callback:
            progress_callback("Searching Git commit history...")

        try:
            repositories = self.git_client.get_repositories(project=self.project)

            for idx, repo in enumerate(repositories):
                if progress_callback:
                    progress_callback(f"Searching commits in repository {idx + 1}/{len(repositories)}: {repo.name}")

                try:
                    # Simple branch class for fallback
                    class SimpleBranch:
                        def __init__(self, name):
                            self.name = name

                    # Determine which branches to search
                    if self.all_branches:
                        # Get all branches for this repository
                        try:
                            branches = self.git_client.get_branches(repository_id=repo.id, project=self.project)
                            if self.debug and progress_callback:
                                progress_callback(f"  Found {len(branches)} branches in {repo.name}")
                        except Exception as e:
                            # If we can't get branches, fall back to default branch
                            if self.debug and progress_callback:
                                progress_callback(f"  Could not get branches via API: {str(e)}")
                            branches = []
                            if repo.default_branch:
                                branches = [SimpleBranch(repo.default_branch)]

                        # If no branches found, try default branch
                        if not branches:
                            default_branch = repo.default_branch or "refs/heads/main"
                            branches = [SimpleBranch(default_branch)]
                    else:
                        # Only search default branch
                        default_branch = repo.default_branch or "refs/heads/main"
                        branches = [SimpleBranch(default_branch)]
                        if self.debug and progress_callback:
                            progress_callback(f"  Searching default branch only: {default_branch}")

                    # Search through all branches
                    for branch in branches:
                        branch_name = branch.name.replace("refs/heads/", "")

                        # Only show branch message if searching all branches or in debug mode
                        if (self.all_branches or self.debug) and progress_callback:
                            progress_callback(f"  → Searching commits in branch: {branch_name}")

                        # Create version descriptor for branch-specific commits
                        version_descriptor = GitVersionDescriptor(version=branch_name, version_type="branch")

                        # Get recent commits (increased limit for better coverage)
                        # Limit to 1000 most recent commits per branch
                        search_criteria = GitQueryCommitsCriteria(
                            top=1000, include_links=True, item_version=version_descriptor
                        )

                        commits = self.git_client.get_commits(
                            repository_id=repo.id, search_criteria=search_criteria, project=self.project
                        )

                        for commit in commits:
                            matching_keywords = []

                            # Check commit message
                            if commit.comment:
                                for keyword in keywords:
                                    if self._contains_keyword(commit.comment, keyword):
                                        matching_keywords.append(keyword)

                            # Check author name
                            if commit.author and commit.author.name:
                                for keyword in keywords:
                                    if self._contains_keyword(commit.author.name, keyword):
                                        if keyword not in matching_keywords:
                                            matching_keywords.append(keyword)

                            # Check author email
                            if commit.author and commit.author.email:
                                for keyword in keywords:
                                    if self._contains_keyword(commit.author.email, keyword):
                                        if keyword not in matching_keywords:
                                            matching_keywords.append(keyword)

                            if matching_keywords:
                                # Get commit details
                                # URL encode components that might contain spaces
                                commit_url = (
                                    f"{self.organization_url}/{quote(self.project)}/_git/{quote(repo.name)}"
                                    f"/commit/{commit.commit_id}"
                                )

                                result = SearchResult(
                                    type="Commit",
                                    name=(
                                        f"Commit in {repo.name} ({branch_name}): {commit.comment[:80]}..."
                                        if len(commit.comment) > 80
                                        else f"Commit in {repo.name} ({branch_name}): {commit.comment}"
                                    ),
                                    project=self.project,
                                    url=commit_url,
                                    matches=matching_keywords,
                                    details={
                                        "commit_id": commit.commit_id[:8],
                                        "repository": repo.name,
                                        "branch": branch_name,
                                        "author": commit.author.name if commit.author else "Unknown",
                                        "author_email": (
                                            commit.author.email if commit.author and commit.author.email else None
                                        ),
                                        "date": (
                                            commit.author.date.isoformat()
                                            if commit.author and commit.author.date
                                            else None
                                        ),
                                        "comment": commit.comment,
                                    },
                                )
                                self.results["Commit"].append(result)

                except Exception as e:
                    if progress_callback:
                        progress_callback(f"Warning: Error searching commits in {repo.name}: {str(e)}")

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching commit history: {str(e)}")

    async def search_work_items(self, keywords: List[str], progress_callback=None):
        """Search all work items for keywords in all fields"""
        if progress_callback:
            progress_callback("Searching work items...")

        try:
            # Get all work items in the project (limit to reasonable number)
            wiql_query = f"""
            SELECT [System.Id]
            FROM WorkItems
            WHERE [System.TeamProject] = '{self.project}'
            ORDER BY [System.ChangedDate] DESC
            """

            wiql = {"query": wiql_query}

            try:
                # Get work items
                query_result = self.work_item_client.query_by_wiql(wiql)

                if query_result.work_items:
                    work_item_ids = [wi.id for wi in query_result.work_items]
                    self.scan_stats["work_items_scanned"] = len(work_item_ids)

                    if progress_callback:
                        progress_callback(f"Checking {len(work_item_ids)} work items for keywords...")

                    # Batch process work items (Azure DevOps API has limits on batch size)
                    batch_size = 200  # Process 200 work items at a time
                    for batch_start in range(0, len(work_item_ids), batch_size):
                        batch_end = min(batch_start + batch_size, len(work_item_ids))
                        batch_ids = work_item_ids[batch_start:batch_end]

                        if progress_callback:
                            progress_callback(
                                f"Fetching work items {batch_start + 1}-{batch_end} of {len(work_item_ids)}..."
                            )

                        try:
                            # Get full work items with all fields for this batch
                            work_items = self.work_item_client.get_work_items(ids=batch_ids, expand="All")

                            for idx, wi in enumerate(work_items):
                                if progress_callback and (batch_start + idx) > 0 and (batch_start + idx) % 50 == 0:
                                    progress_callback(f"Checked {batch_start + idx}/{len(work_item_ids)} work items...")

                                matching_keywords = []
                                matched_fields = []

                                # Check all fields for keywords
                                if wi.fields:
                                    for field_name, field_value in wi.fields.items():
                                        if field_value:
                                            # Convert field value to string for searching
                                            field_str = str(field_value)

                                            # Check each keyword
                                            for keyword in keywords:
                                                if self._contains_keyword(field_str, keyword):
                                                    if keyword not in matching_keywords:
                                                        matching_keywords.append(keyword)
                                                    if field_name not in matched_fields:
                                                        matched_fields.append(field_name)

                                if matching_keywords:
                                    wi_type = wi.fields.get("System.WorkItemType", "Unknown")
                                    wi_title = wi.fields.get("System.Title", "Untitled")

                                    # For work items, collect matching lines from matched text fields
                                    matching_lines = []
                                    for field_name, field_value in wi.fields.items():
                                        if field_value and field_name in matched_fields:
                                            field_str = str(field_value)
                                            field_matching_lines = self._find_matching_lines(
                                                field_str, matching_keywords
                                            )
                                            matching_lines.extend(field_matching_lines)

                                    # Get author/creator info
                                    author_name = None
                                    if wi.fields.get("System.CreatedBy"):
                                        created_by = wi.fields.get("System.CreatedBy")
                                        if isinstance(created_by, dict):
                                            author_name = created_by.get("displayName")
                                        else:
                                            author_name = str(created_by)

                                    result = SearchResult(
                                        type="WorkItem",
                                        name=f"{wi_type} #{wi.id}: {wi_title}",
                                        project=self.project,
                                        url=f"{self.organization_url}/{quote(self.project)}/_workitems/edit/{wi.id}",
                                        matches=matching_keywords,
                                        details={
                                            "id": wi.id,
                                            "type": wi.fields.get("System.WorkItemType"),
                                            "state": wi.fields.get("System.State"),
                                            "assigned_to": (
                                                wi.fields.get("System.AssignedTo", {}).get("displayName")
                                                if isinstance(wi.fields.get("System.AssignedTo"), dict)
                                                else None
                                            ),
                                            # Show first 5 matched fields
                                            "matched_fields": matched_fields[:5],
                                        },
                                        matching_lines=matching_lines if matching_lines else None,
                                        author=author_name,
                                    )
                                    self.results["WorkItem"].append(result)

                                    # Track keyword match statistics
                                    self.scan_stats["work_items_with_matches"] += 1
                                    for kw in matching_keywords:
                                        self.scan_stats["keyword_match_counts"][kw] += 1

                                    if progress_callback:
                                        progress_callback(f"Found match in work item #{wi.id}")

                        except Exception as e:
                            if progress_callback:
                                progress_callback(f"Warning: Error fetching batch {batch_start}-{batch_end}: {str(e)}")
                            continue  # Continue with next batch

            except Exception as e:
                if progress_callback:
                    progress_callback(f"Warning: Error searching work items: {str(e)}")

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching work items: {str(e)}")

    async def search_work_item_history(self, keywords: List[str], progress_callback=None):
        """Search work item history (comments and updates) for keywords"""
        if progress_callback:
            progress_callback("Searching work item history...")

        try:
            # First get all work items in the project
            wiql_query = f"""
            SELECT [System.Id]
            FROM WorkItems
            WHERE [System.TeamProject] = '{self.project}'
            ORDER BY [System.ChangedDate] DESC
            """

            wiql = {"query": wiql_query}
            query_result = self.work_item_client.query_by_wiql(wiql, top=200)

            if query_result.work_items:
                work_item_ids = [wi.id for wi in query_result.work_items]

                if progress_callback:
                    progress_callback(f"Checking history of {len(work_item_ids)} work items...")

                for idx, wi_id in enumerate(work_item_ids):
                    if progress_callback and idx % 50 == 0:
                        progress_callback(f"Checked history for {idx}/{len(work_item_ids)} work items...")

                    try:
                        # Get work item updates (history)
                        updates = self.work_item_client.get_updates(id=wi_id)

                        for update in updates:
                            matching_keywords = []
                            matched_fields = []

                            # Check if fields contain keywords
                            if update.fields:
                                for field_name, field_value in update.fields.items():
                                    if isinstance(field_value, dict):
                                        # Check new value
                                        if "newValue" in field_value and field_value["newValue"]:
                                            value_str = str(field_value["newValue"])
                                            for keyword in keywords:
                                                if self._contains_keyword(value_str, keyword):
                                                    if keyword not in matching_keywords:
                                                        matching_keywords.append(keyword)
                                                    matched_fields.append(field_name)

                            # Check comments in the revision
                            if hasattr(update, "fields") and update.fields:
                                history_field = update.fields.get("System.History")
                                if history_field and isinstance(history_field, dict):
                                    new_value = history_field.get("newValue", "")
                                    if new_value:
                                        for keyword in keywords:
                                            if self._contains_keyword(str(new_value), keyword):
                                                if keyword not in matching_keywords:
                                                    matching_keywords.append(keyword)
                                                if "System.History" not in matched_fields:
                                                    matched_fields.append("Comment/History")

                            if matching_keywords:
                                # Get the work item details
                                wi = self.work_item_client.get_work_item(id=wi_id)

                                wi_type = wi.fields.get("System.WorkItemType", "Unknown")
                                wi_title = wi.fields.get("System.Title", "Untitled")
                                result = SearchResult(
                                    type="WorkItemHistory",
                                    name=f"{wi_type} #{wi_id} History: {wi_title}",
                                    project=self.project,
                                    url=f"{self.organization_url}/{quote(self.project)}/_workitems/edit/{wi_id}",
                                    matches=matching_keywords,
                                    details={
                                        "work_item_id": wi_id,
                                        "revision": update.rev,
                                        "revised_by": (
                                            update.revised_by.display_name if update.revised_by else "Unknown"
                                        ),
                                        "revised_date": (
                                            update.revised_date.isoformat() if update.revised_date else None
                                        ),
                                        "matched_fields": list(set(matched_fields)),
                                    },
                                )
                                self.results["WorkItemHistory"].append(result)

                    except Exception as e:
                        # Skip individual work items that fail
                        if progress_callback and idx < 5:  # Only show first few errors
                            progress_callback(f"Warning: Could not check history for work item {wi_id}: {str(e)}")
                        continue

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching work item history: {str(e)}")

    async def search_pipelines(self, keywords: List[str], progress_callback=None):
        """Search all pipelines for keywords"""
        if progress_callback:
            progress_callback("Searching pipelines...")

        try:
            # Get all build definitions (pipelines)
            definitions = self.build_client.get_definitions(project=self.project)

            for idx, definition in enumerate(definitions):
                if progress_callback:
                    progress_callback(f"Searching pipeline {idx + 1}/{len(definitions)}: {definition.name}")

                # Check if any keyword matches pipeline name or path
                matching_keywords = []
                for kw in keywords:
                    if self._contains_keyword(definition.name, kw) or (
                        definition.path and self._contains_keyword(definition.path, kw)
                    ):
                        matching_keywords.append(kw)

                if matching_keywords:
                    result = SearchResult(
                        type="Pipeline",
                        name=definition.name,
                        project=self.project,
                        url=f"{self.organization_url}/{quote(self.project)}/_build?definitionId={definition.id}",
                        matches=matching_keywords,
                        details={
                            "id": definition.id,
                            "path": definition.path,
                            "type": definition.type,
                            "quality": definition.quality,
                        },
                    )
                    self.results["Pipeline"].append(result)

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching pipelines: {str(e)}")

    async def search_builds(self, keywords: List[str], progress_callback=None):
        """Search build artefacts for keywords"""
        if progress_callback:
            progress_callback("Searching build artefacts...")

        try:
            # Get recent builds
            builds = self.build_client.get_builds(
                project=self.project, top=100  # Limit to recent 100 builds for performance
            )

            for idx, build in enumerate(builds):
                if progress_callback and idx % 10 == 0:
                    progress_callback(f"Searched {idx}/{len(builds)} builds...")

                # Check if any keyword matches build definition name or source branch
                matching_keywords = []
                for kw in keywords:
                    if (build.definition and self._contains_keyword(build.definition.name, kw)) or (
                        build.source_branch and self._contains_keyword(build.source_branch, kw)
                    ):
                        matching_keywords.append(kw)

                if matching_keywords:
                    result = SearchResult(
                        type="Build",
                        name=f"{build.definition.name if build.definition else 'Unknown'} - Build {build.build_number}",
                        project=self.project,
                        url=build._links.additional_properties.get("web", {}).get("href", ""),
                        matches=matching_keywords,
                        details={
                            "id": build.id,
                            "build_number": build.build_number,
                            "status": build.status,
                            "result": build.result,
                            "source_branch": build.source_branch,
                            "start_time": build.start_time.isoformat() if build.start_time else None,
                        },
                    )
                    self.results["Build"].append(result)

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching builds: {str(e)}")

    async def search_wikis(self, keywords: List[str], progress_callback=None):
        """Search wiki files for keywords in file names and content"""
        if progress_callback:
            progress_callback("Searching wiki pages...")

        try:
            # Get all wikis (both project and code wikis) via Wiki API
            searched_wiki_repo_ids = set()
            try:
                all_wikis = self.wiki_client.get_all_wikis(project=self.project)

                # Separate project wikis and code wikis
                project_wikis = [w for w in all_wikis if hasattr(w, "type") and w.type == "projectWiki"]
                code_wikis = [w for w in all_wikis if hasattr(w, "type") and w.type == "codeWiki"]

                if self.debug and progress_callback:
                    progress_callback(
                        f"Found {len(all_wikis)} total wikis " f"({len(project_wikis)} project, {len(code_wikis)} code)"
                    )

                for wiki in project_wikis:
                    self.scan_stats["wikis"].append(
                        {
                            "name": wiki.name,
                            "type": "projectWiki",
                        }
                    )
                    if progress_callback:
                        progress_callback(f"Searching project wiki: {wiki.name}")

                    try:
                        # Get the page hierarchy starting from root
                        # Use recursion_level to get all pages recursively
                        root_page_response = self.wiki_client.get_page(
                            project=self.project,
                            wiki_identifier=wiki.id,
                            path="/",
                            recursion_level="full",
                            include_content=False,
                        )

                        # The response has a 'page' attribute that contains the actual WikiPage object
                        if not hasattr(root_page_response, "page"):
                            if self.debug and progress_callback:
                                progress_callback(f"  Warning: No 'page' attribute in response for wiki {wiki.name}")
                            continue

                        root_page = root_page_response.page

                        # Collect all pages from the hierarchy
                        pages_to_search = []

                        def collect_pages(page, depth=0):
                            """Recursively collect all pages from the hierarchy"""
                            pages_to_search.append(page)
                            # Check for sub_pages attribute
                            if hasattr(page, "sub_pages") and page.sub_pages:
                                for sub_page in page.sub_pages:
                                    collect_pages(sub_page, depth + 1)

                        collect_pages(root_page)

                        if self.debug and progress_callback:
                            progress_callback(f"  Collected {len(pages_to_search)} pages from wiki")

                        for page in pages_to_search:
                            page_path = page.path if hasattr(page, "path") else "/"

                            if self.debug and progress_callback:
                                progress_callback(f"    🔍 Checking wiki page: {page_path}")

                            matching_keywords = []

                            # Check page path/name for keywords
                            if page_path:
                                for keyword in keywords:
                                    if self._contains_keyword(page_path, keyword):
                                        matching_keywords.append(keyword)

                            # Get page content to search
                            try:
                                page_response = self.wiki_client.get_page(
                                    project=self.project,
                                    wiki_identifier=wiki.id,
                                    path=page_path,
                                    include_content=True,
                                )

                                # The response has a 'page' attribute with the actual content
                                if page_response and hasattr(page_response, "page"):
                                    page_obj = page_response.page
                                    if hasattr(page_obj, "content"):
                                        page_content = page_obj.content
                                        # Check content for keywords
                                        for keyword in keywords:
                                            if self._contains_keyword(page_content, keyword):
                                                if keyword not in matching_keywords:
                                                    matching_keywords.append(keyword)
                            except Exception as e:
                                if self.debug and progress_callback:
                                    progress_callback(f"    Warning: Could not read page {page_path}: {str(e)}")

                            if matching_keywords:
                                # Get matching lines from page content if available
                                matching_lines = []
                                author_info = None

                                try:
                                    if "page_content" in locals() and page_content:
                                        matching_lines = self._find_matching_lines(page_content, matching_keywords)

                                    # Try to get author info from page metadata
                                    if hasattr(page_obj, "created_by") and page_obj.created_by:
                                        if hasattr(page_obj.created_by, "display_name"):
                                            author_info = page_obj.created_by.display_name
                                        elif hasattr(page_obj.created_by, "unique_name"):
                                            author_info = page_obj.created_by.unique_name
                                    elif hasattr(page, "created_by") and page.created_by:
                                        if hasattr(page.created_by, "display_name"):
                                            author_info = page.created_by.display_name
                                        elif hasattr(page.created_by, "unique_name"):
                                            author_info = page.created_by.unique_name
                                except Exception:
                                    # Continue without matching lines or author info if extraction fails
                                    pass

                                # Get the URL from the page object itself
                                # The WikiPage object has a remote_url attribute with the actual URL
                                wiki_url = None
                                if hasattr(page, "remote_url") and page.remote_url:
                                    wiki_url = page.remote_url
                                elif hasattr(page, "url") and page.url:
                                    wiki_url = page.url
                                else:
                                    # Fallback: construct URL using page ID if available
                                    page_id = page.id if hasattr(page, "id") else None
                                    if page_id:
                                        wiki_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_wiki/wikis/"
                                            f"{quote(wiki.name)}/{page_id}"
                                        )
                                    else:
                                        # Last resort: use path-based URL with proper encoding
                                        wiki_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_wiki/wikis/"
                                            f"{quote(wiki.name)}?pagePath={quote(page_path)}"
                                        )

                                result = SearchResult(
                                    type="WikiPage",
                                    name=f"{wiki.name}: {page_path}",
                                    project=self.project,
                                    url=wiki_url,
                                    matches=list(set(matching_keywords)),
                                    details={
                                        "wiki_name": wiki.name,
                                        "page_path": page_path,
                                    },
                                    matching_lines=matching_lines if matching_lines else None,
                                    author=author_info,
                                )
                                self.results["WikiPage"].append(result)

                    except Exception as e:
                        if progress_callback:
                            progress_callback(f"Warning: Error searching project wiki {wiki.name}: {str(e)}")

                # Search code wikis via the Wiki API
                for wiki in code_wikis:
                    # Track the backing repository ID to avoid duplicate scanning
                    if hasattr(wiki, "repository_id") and wiki.repository_id:
                        searched_wiki_repo_ids.add(str(wiki.repository_id))

                    self.scan_stats["wikis"].append(
                        {
                            "name": wiki.name,
                            "type": "codeWiki",
                        }
                    )

                    if progress_callback:
                        progress_callback(f"Searching code wiki: {wiki.name}")

                    try:
                        root_page_response = self.wiki_client.get_page(
                            project=self.project,
                            wiki_identifier=wiki.id,
                            path="/",
                            recursion_level="full",
                            include_content=False,
                        )

                        if not hasattr(root_page_response, "page"):
                            if self.debug and progress_callback:
                                progress_callback(
                                    f"  Warning: No 'page' attribute in response for code wiki {wiki.name}"
                                )
                            continue

                        root_page = root_page_response.page

                        pages_to_search = []

                        def collect_code_wiki_pages(page, depth=0):
                            """Recursively collect all pages from the hierarchy"""
                            pages_to_search.append(page)
                            if hasattr(page, "sub_pages") and page.sub_pages:
                                for sub_page in page.sub_pages:
                                    collect_code_wiki_pages(sub_page, depth + 1)

                        collect_code_wiki_pages(root_page)

                        if self.debug and progress_callback:
                            progress_callback(f"  Collected {len(pages_to_search)} pages from code wiki")

                        for page in pages_to_search:
                            page_path = page.path if hasattr(page, "path") else "/"

                            matching_keywords = []

                            if page_path:
                                for keyword in keywords:
                                    if self._contains_keyword(page_path, keyword):
                                        matching_keywords.append(keyword)

                            try:
                                page_response = self.wiki_client.get_page(
                                    project=self.project,
                                    wiki_identifier=wiki.id,
                                    path=page_path,
                                    include_content=True,
                                )

                                if page_response and hasattr(page_response, "page"):
                                    page_obj = page_response.page
                                    if hasattr(page_obj, "content"):
                                        page_content = page_obj.content
                                        for keyword in keywords:
                                            if self._contains_keyword(page_content, keyword):
                                                if keyword not in matching_keywords:
                                                    matching_keywords.append(keyword)
                            except Exception as e:
                                if self.debug and progress_callback:
                                    progress_callback(f"    Warning: Could not read page {page_path}: {str(e)}")

                            if matching_keywords:
                                matching_lines = []
                                author_info = None

                                try:
                                    if "page_content" in locals() and page_content:
                                        matching_lines = self._find_matching_lines(page_content, matching_keywords)

                                    if hasattr(page_obj, "created_by") and page_obj.created_by:
                                        if hasattr(page_obj.created_by, "display_name"):
                                            author_info = page_obj.created_by.display_name
                                        elif hasattr(page_obj.created_by, "unique_name"):
                                            author_info = page_obj.created_by.unique_name
                                    elif hasattr(page, "created_by") and page.created_by:
                                        if hasattr(page.created_by, "display_name"):
                                            author_info = page.created_by.display_name
                                        elif hasattr(page.created_by, "unique_name"):
                                            author_info = page.created_by.unique_name
                                except Exception:
                                    pass

                                wiki_url = None
                                if hasattr(page, "remote_url") and page.remote_url:
                                    wiki_url = page.remote_url
                                elif hasattr(page, "url") and page.url:
                                    wiki_url = page.url
                                else:
                                    page_id = page.id if hasattr(page, "id") else None
                                    if page_id:
                                        wiki_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_wiki/wikis/"
                                            f"{quote(wiki.name)}/{page_id}"
                                        )
                                    else:
                                        wiki_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_wiki/wikis/"
                                            f"{quote(wiki.name)}?pagePath={quote(page_path)}"
                                        )

                                result = SearchResult(
                                    type="WikiPage",
                                    name=f"{wiki.name}: {page_path}",
                                    project=self.project,
                                    url=wiki_url,
                                    matches=list(set(matching_keywords)),
                                    details={
                                        "wiki_name": wiki.name,
                                        "wiki_type": "codeWiki",
                                        "page_path": page_path,
                                    },
                                    matching_lines=matching_lines if matching_lines else None,
                                    author=author_info,
                                )
                                self.results["WikiPage"].append(result)

                    except Exception as e:
                        if progress_callback:
                            progress_callback(f"Warning: Error searching code wiki {wiki.name}: {str(e)}")

            except Exception as e:
                if self.debug and progress_callback:
                    progress_callback(f"Could not get wikis: {str(e)}")

            # Also search for code wiki repos not already covered by the Wiki API
            repositories = self.git_client.get_repositories(project=self.project)
            wiki_repos = [
                repo
                for repo in repositories
                if repo.name.endswith(".wiki") and str(repo.id) not in searched_wiki_repo_ids
            ]

            if self.debug and progress_callback:
                progress_callback(
                    f"Found {len(wiki_repos)} additional code wiki repositories (not covered by Wiki API)"
                )
                if wiki_repos:
                    for wr in wiki_repos:
                        progress_callback(f"  Code wiki: {wr.name} (id: {wr.id})")

            for wiki_repo in wiki_repos:
                self.scan_stats["wikis"].append(
                    {
                        "name": wiki_repo.name,
                        "type": "codeWiki (git fallback)",
                    }
                )
                if progress_callback:
                    progress_callback(f"Searching wiki: {wiki_repo.name}")

                try:
                    # Simple branch class for fallback
                    class SimpleBranch:
                        def __init__(self, name):
                            self.name = name

                    # Determine which branches to search
                    if self.all_branches:
                        # Get all branches for this wiki repository
                        try:
                            branches = self.git_client.get_branches(repository_id=wiki_repo.id, project=self.project)
                            if self.debug and progress_callback:
                                progress_callback(f"  Found {len(branches)} branches via API")
                        except Exception as e:
                            # If we can't get branches, fall back to default branch
                            if self.debug and progress_callback:
                                progress_callback(f"  Could not get branches via API: {str(e)}")
                            branches = []
                            if wiki_repo.default_branch:
                                branches = [SimpleBranch(wiki_repo.default_branch)]

                        # If no branches found, try common wiki branch names
                        if not branches:
                            branches = [SimpleBranch("refs/heads/wikiMaster"), SimpleBranch("refs/heads/main")]
                    else:
                        # Only search default branch or wikiMaster
                        if wiki_repo.default_branch:
                            branches = [SimpleBranch(wiki_repo.default_branch)]
                        else:
                            branches = [SimpleBranch("refs/heads/wikiMaster")]
                        if self.debug and progress_callback:
                            progress_callback(f"  Searching default wiki branch only: {branches[0].name}")

                    # Search through all branches
                    for branch in branches:
                        branch_name = branch.name.replace("refs/heads/", "")

                        # Only show branch message if searching all branches or in debug mode
                        if (self.all_branches or self.debug) and progress_callback:
                            progress_callback(f"  → Searching wiki branch: {branch_name}")

                        # Create version descriptor
                        version_descriptor = GitVersionDescriptor(version=branch_name, version_type="branch")

                        # Get all items (files) in the wiki repository for this branch
                        try:
                            if self.debug and progress_callback:
                                progress_callback(f"    Attempting to get items from branch {branch_name}...")

                            # Get all items recursively (including files in subdirectories)
                            items = self.git_client.get_items(
                                repository_id=wiki_repo.id,
                                project=self.project,
                                version_descriptor=version_descriptor,
                                recursion_level="Full",  # Get all files recursively
                            )

                            if self.debug and progress_callback:
                                progress_callback(f"    Found {len(items)} total items in branch {branch_name}")

                            # Search through wiki files
                            for item in items:
                                if item.git_object_type == "blob":  # It's a file
                                    if self.debug and progress_callback:
                                        progress_callback(f"    🔍 Checking file: {item.path}")

                                    matching_keywords = []

                                    # Check if filename contains keywords
                                    for keyword in keywords:
                                        if self._contains_keyword(item.path, keyword):
                                            matching_keywords.append(keyword)

                                    # Always check file content for text files (not just if filename didn't match)
                                    if item.path:
                                        # Wiki files are usually markdown or other text files
                                        searchable_extensions = [
                                            ".md",
                                            ".txt",
                                            ".html",
                                            ".json",
                                            ".xml",
                                            ".yaml",
                                            ".yml",
                                        ]
                                        if any(item.path.lower().endswith(ext) for ext in searchable_extensions):
                                            try:
                                                # Get file content
                                                content_stream = self.git_client.get_item_text(
                                                    repository_id=wiki_repo.id,
                                                    path=item.path,
                                                    project=self.project,
                                                    version_descriptor=version_descriptor,
                                                )
                                                if content_stream:
                                                    content = content_stream.read()
                                                    if isinstance(content, bytes):
                                                        content = content.decode("utf-8", errors="ignore")

                                                    # Check content for keywords
                                                    for keyword in keywords:
                                                        if self._contains_keyword(content, keyword):
                                                            if keyword not in matching_keywords:
                                                                matching_keywords.append(keyword)
                                            except Exception as e:
                                                # Log files that can't be read for debugging
                                                if progress_callback:
                                                    progress_callback(
                                                        f"    Warning: Could not read {item.path}: {str(e)}"
                                                    )

                                    if matching_keywords:
                                        # Get matching lines from content if available
                                        matching_lines = []
                                        author_info = None

                                        try:
                                            if "content" in locals() and content and isinstance(content, str):
                                                matching_lines = self._find_matching_lines(content, matching_keywords)

                                            # Try to get author info from latest commit for this wiki file
                                            commits = self.git_client.get_commits(
                                                repository_id=wiki_repo.id,
                                                search_criteria={"item_path": item.path, "top": 1},
                                                project=self.project,
                                            )
                                            if commits and len(commits) > 0:
                                                author_info = commits[0].author.name if commits[0].author else None
                                        except Exception:
                                            # Continue without matching lines or author info if extraction fails
                                            pass

                                        # Create direct link to the wiki page
                                        # Remove .md extension and convert path for wiki URL
                                        wiki_path = item.path.replace(".md", "").replace("\\", "/")
                                        wiki_name = wiki_repo.name.replace(".wiki", "")
                                        # URL encode components that might contain spaces
                                        wiki_url = (
                                            f"{self.organization_url}/{quote(self.project)}/_wiki/wikis/"
                                            f"{quote(wiki_name)}?pagePath={quote(wiki_path)}"
                                        )

                                        result = SearchResult(
                                            type="WikiPage",
                                            name=f"{wiki_name}: {wiki_path}",
                                            project=self.project,
                                            url=wiki_url,
                                            matches=list(set(matching_keywords)),
                                            details={
                                                "wiki_name": wiki_name,
                                                "page_path": wiki_path,
                                                "file_path": item.path,
                                                "branch": branch_name,
                                            },
                                            matching_lines=matching_lines if matching_lines else None,
                                            author=author_info,
                                        )
                                        self.results["WikiPage"].append(result)

                        except Exception as e:
                            if progress_callback:
                                progress_callback(
                                    f"Warning: Could not search branch {branch_name} in wiki {wiki_repo.name}: {str(e)}"
                                )

                except Exception as e:
                    if progress_callback:
                        progress_callback(f"Warning: Error searching wiki {wiki_repo.name}: {str(e)}")

        except Exception as e:
            if progress_callback:
                progress_callback(f"Error searching wikis: {str(e)}")

    async def search_all(self, keywords: List[str], progress_callback=None):
        """Search all artifact types concurrently"""
        # Record start time
        self.scan_start_time = datetime.now()

        if progress_callback:
            progress_callback(f"Starting search for {len(keywords)} keywords across all artefacts...")
            progress_callback(f"Scan started at: {self.scan_start_time.strftime('%Y-%m-%d %H:%M:%S')}")

        # Run all searches concurrently for better performance
        await asyncio.gather(
            self.search_repositories(keywords, progress_callback),
            self.search_commit_history(keywords, progress_callback),
            self.search_work_items(keywords, progress_callback),
            self.search_work_item_history(keywords, progress_callback),
            self.search_pipelines(keywords, progress_callback),
            self.search_builds(keywords, progress_callback),
            self.search_wikis(keywords, progress_callback),
            return_exceptions=True,
        )

        # Record end time
        self.scan_end_time = datetime.now()
        scan_duration = self.scan_end_time - self.scan_start_time

        if progress_callback:
            progress_callback("Search complete!")
            progress_callback(f"Scan ended at: {self.scan_end_time.strftime('%Y-%m-%d %H:%M:%S')}")
            progress_callback(f"Total scan duration: {scan_duration}")

    def get_sorted_results(self) -> Dict[str, List[SearchResult]]:
        """Get results sorted by type"""
        # Remove duplicates based on name and type
        deduplicated = defaultdict(list)
        for result_type, results in self.results.items():
            seen = set()
            for result in results:
                key = (result.name, result.project)
                if key not in seen:
                    seen.add(key)
                    deduplicated[result_type].append(result)

        # Sort each type's results by name
        for result_type in deduplicated:
            deduplicated[result_type].sort(key=lambda x: x.name)

        return dict(sorted(deduplicated.items()))

    def print_results(self):
        """Print results in a formatted way"""
        sorted_results = self.get_sorted_results()

        print("\n" + "=" * 80)
        print("SEARCH RESULTS")
        print("=" * 80)

        # Print timing information
        if self.scan_start_time and self.scan_end_time:
            scan_duration = self.scan_end_time - self.scan_start_time
            print(f"\n⏱️  Scan Start Time: {self.scan_start_time.strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"⏱️  Scan End Time:   {self.scan_end_time.strftime('%Y-%m-%d %H:%M:%S')}")
            print(f"⏱️  Total Duration:  {scan_duration}")

        total_count = sum(len(results) for results in sorted_results.values())
        print(f"\nTotal results found: {total_count}")

        for result_type, results in sorted_results.items():
            print(f"\n{'-' * 80}")
            print(f"{result_type.upper()} ({len(results)} results)")
            print(f"{'-' * 80}")

            for result in results:
                print(f"\n  📄 {result.name}")
                print(f"  🔗 Direct Link: {result.url}")

                # Show keywords with per-keyword line numbers for repository files
                if result.type == "RepositoryFile" and result.keyword_lines:
                    keyword_parts = []
                    for kw in result.matches:
                        if kw in result.keyword_lines:
                            lines_str = ", ".join(f"LN {ln}" for ln in result.keyword_lines[kw])
                            keyword_parts.append(f"{kw} ({lines_str})")
                        else:
                            keyword_parts.append(kw)
                    print(f"  🔍 Keywords: {', '.join(keyword_parts)}")
                else:
                    print(f"  🔍 Keywords: {', '.join(result.matches)}")

                # Show matching lines for repo files, work items, and wiki pages
                if result.type in ["RepositoryFile", "WorkItem", "WikiPage"] and result.matching_lines:
                    if len(result.matching_lines) == 1:
                        print(f"  📝 Match: '{result.matching_lines[0]}'")
                    else:
                        quoted_lines = [f"'{line}'" for line in result.matching_lines]
                        print(f"  📝 Matches: {', '.join(quoted_lines)}")
                elif result.type not in ["RepositoryFile"] and result.line_numbers:
                    if len(result.line_numbers) == 1:
                        print(f"  📍 Line: {result.line_numbers[0]}")
                    else:
                        print(f"  📍 Lines: {', '.join(map(str, result.line_numbers))}")

                # Show author if available
                if result.author:
                    print(f"  👤 Author: {result.author}")

                if result.details:
                    details_str = ", ".join(
                        [f"{k}: {v}" for k, v in result.details.items() if k not in ["repository_id", "file_path"]]
                    )
                    if details_str:
                        print(f"  ℹ️  Details: {details_str}")

    def save_results_markdown(self, keywords: List[str]) -> str:
        """Save results to a markdown file with timestamp"""
        sorted_results = self.get_sorted_results()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"azdo_search_results_{timestamp}.md"

        total_count = sum(len(results) for results in sorted_results.values())

        with open(filename, "w", encoding="utf-8") as f:
            # Header
            f.write("# Azure DevOps Search Results\n\n")
            f.write(f"**Generated:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(f"**Organization:** {self.organization_url}\n\n")
            f.write(f"**Project:** {self.project}\n\n")
            f.write(f"**Keywords:** {', '.join(keywords)}\n\n")
            f.write(f"**Case Sensitive:** {'Yes' if self.case_sensitive else 'No'}\n\n")
            f.write(f"**All Branches:** {'Yes' if self.all_branches else 'No (default branch only)'}\n\n")
            f.write(f"**Whole Word Only:** {'Yes' if self.whole_word_only else 'No'}\n\n")

            # Add timing information
            if self.scan_start_time and self.scan_end_time:
                scan_duration = self.scan_end_time - self.scan_start_time
                f.write(f"**Scan Start Time:** {self.scan_start_time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
                f.write(f"**Scan End Time:** {self.scan_end_time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
                f.write(f"**Total Scan Duration:** {scan_duration}\n\n")

            f.write(f"**Total Results:** {total_count}\n\n")
            f.write("---\n\n")

            # Scan Summary
            f.write("## Scan Summary\n\n")

            # Repositories table
            repos = self.scan_stats.get("repositories", [])
            total_branches = sum(r.get("branches_searched", 0) for r in repos)
            f.write(f"### Repositories ({len(repos)} total, {total_branches} branches searched)\n\n")
            if repos:
                f.write("| Repository | Branches Searched |\n")
                f.write("|---|---|\n")
                for repo in sorted(repos, key=lambda r: r["name"]):
                    f.write(f"| {repo['name']} | {repo['branches_searched']} |\n")
                f.write("\n")

            # Wikis table
            wikis = self.scan_stats.get("wikis", [])
            f.write(f"### Wikis ({len(wikis)} total)\n\n")
            if wikis:
                f.write("| Wiki | Type |\n")
                f.write("|---|---|\n")
                for wiki in sorted(wikis, key=lambda w: w["name"]):
                    f.write(f"| {wiki['name']} | {wiki['type']} |\n")
                f.write("\n")

            # Work Items summary
            wi_scanned = self.scan_stats.get("work_items_scanned", 0)
            wi_matched = self.scan_stats.get("work_items_with_matches", 0)
            keyword_counts = self.scan_stats.get("keyword_match_counts", {})
            f.write(f"### Work Items ({wi_scanned} scanned, {wi_matched} with matches)\n\n")
            if keyword_counts:
                f.write("| Keyword | Work Items Containing |\n")
                f.write("|---|---|\n")
                for kw in sorted(keyword_counts.keys()):
                    f.write(f"| {kw} | {keyword_counts[kw]} |\n")
                f.write("\n")

            f.write("---\n\n")

            # Table of Contents
            f.write("## Table of Contents\n\n")
            for result_type, results in sorted_results.items():
                f.write(f"- [{result_type}](#{result_type.lower().replace(' ', '-')}) ({len(results)} results)\n")
            f.write("\n---\n\n")

            # Results by type
            for result_type, results in sorted_results.items():
                f.write(f"## {result_type}\n\n")
                f.write(f"**Count:** {len(results)}\n\n")

                for i, result in enumerate(results, 1):
                    f.write(f"### {i}. {result.name}\n\n")
                    f.write(f"**Direct Link:** [{result.url}]({result.url})\n\n")

                    # Show keywords with per-keyword line numbers for repository files
                    if result.type == "RepositoryFile" and result.keyword_lines:
                        keyword_parts = []
                        for kw in result.matches:
                            if kw in result.keyword_lines:
                                lines_str = ", ".join(f"LN {ln}" for ln in result.keyword_lines[kw])
                                keyword_parts.append(f"{kw} ({lines_str})")
                            else:
                                keyword_parts.append(kw)
                        f.write(f"**Matching Keywords:** {', '.join(keyword_parts)}\n\n")
                    else:
                        f.write(f"**Matching Keywords:** {', '.join(result.matches)}\n\n")

                    # Add matching lines for repo files, work items, and wiki pages
                    if result.type in ["RepositoryFile", "WorkItem", "WikiPage"] and result.matching_lines:
                        if len(result.matching_lines) == 1:
                            f.write(f"**Matching Content:** `{result.matching_lines[0]}`\n\n")
                        else:
                            f.write("**Matching Content:**\n")
                            for line in result.matching_lines:
                                f.write(f"- `{line}`\n")
                            f.write("\n")
                    elif result.type not in ["RepositoryFile"] and result.line_numbers:
                        if len(result.line_numbers) == 1:
                            f.write(f"**Line:** {result.line_numbers[0]}\n\n")
                        else:
                            f.write(f"**Lines:** {', '.join(map(str, result.line_numbers))}\n\n")

                    # Add author if available
                    if result.author:
                        f.write(f"**Author:** {result.author}\n\n")

                    if result.details:
                        filtered_details = {
                            k: v for k, v in result.details.items() if k not in ["repository_id", "file_path"]
                        }
                        if filtered_details:
                            f.write("**Details:**\n")
                            for key, value in filtered_details.items():
                                f.write(f"- **{key}:** {value}\n")
                            f.write("\n")

                    f.write("---\n\n")

        return filename


# ANSI colour codes for CLI output. Colour is disabled automatically when stdout
# is not a TTY (e.g. when output is piped or redirected to a file).
_COLOR_ENABLED = sys.stdout.isatty()
COLOR_RESET = "\033[0m"
COLOR_RED = "\033[31m"
COLOR_YELLOW = "\033[33m"


def _colorize(text: str, color: str) -> str:
    """Wrap text in an ANSI colour code when colour output is enabled."""
    if not _COLOR_ENABLED:
        return text
    return f"{color}{text}{COLOR_RESET}"


def load_keywords(filepath: str = "keywords.txt") -> List[str]:
    """Load keywords from a file"""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            keywords = [line.strip() for line in f if line.strip() and not line.strip().startswith("#")]
        return keywords
    except FileNotFoundError:
        print(_colorize(f"Error: Could not find {filepath}", COLOR_RED))
        return []


def progress_printer(message: str):
    """Callback function to print progress, highlighting warnings and errors."""
    timestamp = f"[{datetime.now().strftime('%H:%M:%S')}]"
    lowered = message.lower()

    if any(token in lowered for token in ("error", "failed", "❌")):
        color = COLOR_RED
    elif any(token in lowered for token in ("warning", "could not", "unable", "⚠")):
        color = COLOR_YELLOW
    else:
        color = None

    if color:
        print(f"{_colorize(timestamp, color)} {_colorize(message, color)}")
    else:
        print(f"{timestamp} {message}")


async def main():
    """Main entry point"""
    print("Azure DevOps Artifact Searcher")
    print("=" * 80)

    # Get inputs
    if len(sys.argv) >= 4:
        organization_url = sys.argv[1]
        project = sys.argv[2]
        pat = sys.argv[3]
        keywords_file = sys.argv[4] if len(sys.argv) > 4 else "keywords.txt"
        case_sensitive = sys.argv[5].lower() == "true" if len(sys.argv) > 5 else False
        debug = sys.argv[6].lower() == "true" if len(sys.argv) > 6 else False
        all_branches = sys.argv[7].lower() == "true" if len(sys.argv) > 7 else False
        whole_word_only = sys.argv[8].lower() == "true" if len(sys.argv) > 8 else False
    else:
        print(
            "\nUsage: python azdo_scraper.py <organization_url> <project> <pat> "
            "[keywords_file] [case_sensitive] [debug] [all_branches]"
        )
        print(
            "\nExample: python azdo_scraper.py https://dev.azure.com/myorg MyProject "
            "my-pat-token keywords.txt true false true"
        )
        print("\nAlternatively, you can enter the details interactively:\n")

        organization_url = input("Enter Azure DevOps organization URL (e.g., https://dev.azure.com/myorg): ").strip()
        project = input("Enter project name: ").strip()
        pat = input("Enter Personal Access Token (PAT): ").strip()
        keywords_file = input("Enter keywords file path (default: keywords.txt): ").strip() or "keywords.txt"
        case_sensitive_input = input("Case sensitive search? (true/false, default: false): ").strip().lower()
        case_sensitive = case_sensitive_input == "true"
        debug_input = input("Enable debug logging? (true/false, default: false): ").strip().lower()
        debug = debug_input == "true"
        all_branches_input = input("Search all branches? (true/false, default: false): ").strip().lower()
        all_branches = all_branches_input == "true"
        whole_word_input = input("Match whole words only? (true/false, default: false): ").strip().lower()
        whole_word_only = whole_word_input == "true"

    # Validate inputs
    if not organization_url or not project or not pat:
        print(_colorize("Error: Organization URL, project name, and PAT are required!", COLOR_RED))
        sys.exit(1)

    # Load keywords
    print(f"\nLoading keywords from {keywords_file}...")
    keywords = load_keywords(keywords_file)

    if not keywords:
        print(_colorize("Error: No keywords found in keywords file!", COLOR_RED))
        sys.exit(1)

    print(f"Loaded {len(keywords)} keywords: {', '.join(keywords)}")
    print(f"Case sensitive search: {case_sensitive}")
    print(f"Debug logging: {debug}")
    print(f"Search all branches: {all_branches}")
    print(f"Whole word only search: {whole_word_only}")

    # Create searcher and run search
    searcher = AzureDevOpsSearcher(
        organization_url,
        project,
        pat,
        case_sensitive,
        debug,
        all_branches,
        whole_word_only,
    )

    print("\nStarting search...\n")
    await searcher.search_all(keywords, progress_callback=progress_printer)

    # Print results to console
    searcher.print_results()

    # Save results to markdown file
    markdown_file = searcher.save_results_markdown(keywords)
    print(f"\n📄 Results saved to: {markdown_file}")

    print("\n" + "=" * 80)
    print("Search complete!")


if __name__ == "__main__":
    asyncio.run(main())
