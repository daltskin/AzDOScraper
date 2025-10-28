# GitHub Copilot Instructions for AzDO_Scraper

## Project Overview

This is an Azure DevOps artifact scraper that searches across multiple artifact types (repositories, work items, commits, pipelines, builds, wikis) for specified keywords. The application uses async/await patterns for concurrent searches and generates both console output and timestamped markdown reports.

## Code Style & Standards

### Python Best Practices

1. **Line Length**: Maximum 120 characters (enforced by black, flake8, and pylint)
2. **Formatting**: Use `black` with `--line-length=120` for all code formatting
3. **Type Hints**: Always include type hints for function parameters and return values
4. **Async/Await**: Use async patterns for I/O operations, especially API calls
5. **Docstrings**: Include clear docstrings for all classes and public methods
6. **Error Handling**: Use broad exception catching for API calls with informative error messages

### Project-Specific Conventions

1. **Search Methods**: All search methods should:
   - Accept `keywords: List[str]` and optional `progress_callback`
   - Use `self._contains_keyword()` helper for case-sensitive/insensitive comparisons
   - Return results via `self.results[artifact_type].append(result)`
   - Include comprehensive error handling with progress callback notifications

2. **SearchResult Objects**: Always create results with:
   - `type`: Artifact type (e.g., "WorkItem", "RepositoryFile", "Pipeline")
   - `name`: Descriptive name with context
   - `project`: Project name
   - `url`: Direct link to the artifact in Azure DevOps
   - `matches`: List of matching keywords
   - `details`: Dictionary of relevant metadata (exclude internal IDs like repository_id)

3. **Case Sensitivity**: Always use `self._contains_keyword()` for string comparisons:
   ```python
   # ✅ Correct
   if self._contains_keyword(text, keyword):
   
   # ❌ Wrong
   if keyword.lower() in text.lower():
   ```

4. **URL Construction**: Use consistent URL patterns:
   - Work Items: `{org_url}/{project}/_workitems/edit/{id}`
   - Repositories: `{org_url}/{project}/_git/{repo_name}`
   - Files: `{org_url}/{project}/_git/{repo}?path={path}&version=GB{branch}`
   - Commits: `{org_url}/{project}/_git/{repo}/commit/{commit_id}`
   - Pipelines: `{org_url}/{project}/_build?definitionId={id}`
   - Builds: `{org_url}/{project}/_build/results?buildId={id}`

5. **Batching**: When fetching large datasets (>200 items), use batching:
   ```python
   BATCH_SIZE = 200
   for batch_start in range(0, len(items), BATCH_SIZE):
       batch_end = min(batch_start + BATCH_SIZE, len(items))
       batch = items[batch_start:batch_end]
       # Process batch...
   ```

## Architecture

### Class Structure

- **AzureDevOpsSearcher**: Main class that coordinates all searches
  - `__init__`: Initialize Azure DevOps clients and set case_sensitive flag
  - `_contains_keyword()`: Centralized keyword matching logic
  - `search_*()`: Async methods for each artifact type
  - `search_all()`: Orchestrates concurrent searches
  - `get_sorted_results()`: Deduplicates and sorts results
  - `print_results()`: Console output formatting
  - `save_results_markdown()`: Generate timestamped markdown reports

### API Clients

The project uses these Azure DevOps SDK clients:
- `GitClient`: Repository and commit operations
- `WorkItemTrackingClient`: Work items and history
- `BuildClient`: Build definitions and builds
- `PipelinesClient`: Pipeline operations
- `WikiClient`: Wiki operations

### Azure DevOps API Patterns

1. **Query Work Items**: Use WIQL (Work Item Query Language)
   ```python
   wiql = Wiql(query="SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project")
   result = work_item_client.query_by_wiql(wiql)
   ```

2. **Commit Search**: Use `GitQueryCommitsCriteria` objects
   ```python
   criteria = GitQueryCommitsCriteria(top=100, include_links=True)
   commits = git_client.get_commits(repository_id, search_criteria=criteria, project=project)
   ```

3. **Work Item Expansion**: Use `expand` parameter for detailed fields
   ```python
   work_items = work_item_client.get_work_items(ids, expand="All")
   ```

## Common Maintenance Tasks

### Adding a New Search Type

1. Create async method: `async def search_new_type(self, keywords: List[str], progress_callback=None)`
2. Initialize results dictionary key in `__init__`: `self.results["NewType"] = []`
3. Implement search logic with error handling
4. Use `self._contains_keyword()` for all text matching
5. Create SearchResult objects with proper URLs
6. Add to `search_all()` in `asyncio.gather()` call

### Updating API Calls

- Always use proper Azure DevOps SDK model objects (not dicts)
- Check SDK documentation for correct parameter names
- Include error handling for API rate limits and timeouts
- Use batching for operations that return many results

### Modifying Output Format

- **Console**: Update `print_results()` method
- **Markdown**: Update `save_results_markdown()` method
- Keep both outputs in sync for consistency

## Testing

### Running the Application

```bash
# Using Make (recommended)
make AZDO_ORG=https://dev.azure.com/org AZDO_PROJECT=project AZDO_PAT=token run
make AZDO_ORG=https://dev.azure.com/org AZDO_PROJECT=project AZDO_PAT=token CASE_SENSITIVE=true run

# Direct Python
python azdo_scraper.py <org_url> <project> <pat> [keyterms.txt] [true|false]
```

### Code Quality Checks

```bash
make check    # Format check + linting
make format   # Auto-format with black
make lint     # Run flake8 and pylint
```

### Keywords File

- One keyword per line in `keyterms.txt`
- Lines starting with `#` are comments
- Empty lines are ignored

## Performance Considerations

1. **Async Operations**: All search methods run concurrently via `asyncio.gather()`
2. **Batching**: Work item fetches limited to 200 items per request
3. **Build Limits**: Build search limited to 100 most recent builds
4. **Progress Callbacks**: Use sparingly to avoid console spam

## Common Pitfalls

1. ❌ **Don't** use dict parameters for Azure DevOps API calls - use proper model objects
2. ❌ **Don't** pass `project` parameter to `query_by_wiql()` - it doesn't accept it
3. ❌ **Don't** fetch all work items at once - use batching to avoid API 500 errors
4. ❌ **Don't** use direct string comparison - always use `self._contains_keyword()`
5. ❌ **Don't** forget to update both console and markdown output when adding fields

## Dependencies

- `azure-devops>=7.1.0b4`: Azure DevOps Python SDK (beta for latest features)
- `aiohttp>=3.13.1`: Async HTTP client
- `requests>=2.32.5`: Sync HTTP requests
- `msrest>=0.7.1`: Microsoft REST client

## Environment

- **Python**: 3.8 or higher
- **Development**: Use `make install-dev` for dev dependencies (black, flake8, pylint)
- **Line Length**: 120 characters (configured in Makefile, black, flake8, pylint)

## Future Enhancements

When considering new features:
1. Maintain async patterns for performance
2. Add new artifact types following existing search method patterns
3. Consider API rate limits and implement throttling if needed
4. Keep markdown and console outputs synchronized
5. Update README with new features and usage examples
6. Add appropriate type hints and docstrings
7. Test with both case-sensitive and case-insensitive searches

## Code Review Checklist

- [ ] Type hints on all function parameters and returns
- [ ] Uses `self._contains_keyword()` for text matching
- [ ] Includes error handling with progress callbacks
- [ ] Creates direct URLs to Azure DevOps artefacts
- [ ] Batches large API requests (>200 items)
- [ ] Updates both `print_results()` and `save_results_markdown()` if needed
- [ ] Follows 120-character line length limit
- [ ] Formatted with black
- [ ] Passes `make check` without critical errors
- [ ] Includes appropriate docstrings
- [ ] Uses async/await for I/O operations
