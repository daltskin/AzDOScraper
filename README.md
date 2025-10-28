# Azure DevOps Artifact Scraper

A Python application that searches all Azure DevOps artifacts for specified keywords and returns results sorted by type.

## Features

- **Concurrent Search**: Searches multiple artifact types simultaneously for optimal performance
- **Progress Tracking**: Keeps users informed with real-time progress updates
- **Case-Sensitive Search**: Optional flag to enable exact case matching for keywords
- **Markdown Report Generation**: Automatically saves results to timestamped markdown files
- **Comprehensive Coverage**: Searches across:
  - Git repositories (file names and content)
  - Work items (all fields including custom fields)
  - Commit history
  - Work item update history
  - Pipelines (build definitions)
  - Build artifacts
  - Project wikis
- **Sorted Results**: Returns results organized by artifact type with direct links
- **Flexible Input**: Accepts Azure DevOps project name and PAT token as inputs
- **Keyword File Support**: Reads search keywords from a configurable file
- **Batch Processing**: Efficiently handles large result sets with automatic batching

## Installation

1. Install Python 3.8 or higher

2. Install required dependencies:
```bash
pip install -r requirements.txt
```

## Configuration

1. Create or edit the `keyterms.txt` file with your search keywords (one per line):
```
authentication
security
database
api
```

2. Generate a Personal Access Token (PAT) in Azure DevOps:
   - Go to User Settings → Personal access tokens
   - Create a new token with at least these scopes:
     - Code: Read
     - Work Items: Read
     - Build: Read
     - Project and Team: Read

## Usage

### Command Line Arguments

```bash
python azdo_scraper.py <organization_url> <project> <pat> [keyterms_file] [case_sensitive]
```

**Parameters:**
- `organization_url`: Your Azure DevOps organization URL (e.g., https://dev.azure.com/myorg)
- `project`: Project name
- `pat`: Personal Access Token
- `keyterms_file`: (Optional) Path to keywords file, defaults to `keyterms.txt`
- `case_sensitive`: (Optional) Enable case-sensitive search (`true` or `false`, defaults to `false`)

**Examples:**

Case-insensitive search (default):
```bash
python azdo_scraper.py https://dev.azure.com/myorg MyProject dj2k3n4m5n6o7p8q9r0s1t2u3v4w5x6y7z8a9b0c keyterms.txt
```

Case-sensitive search:
```bash
python azdo_scraper.py https://dev.azure.com/myorg MyProject dj2k3n4m5n6o7p8q9r0s1t2u3v4w5x6y7z8a9b0c keyterms.txt true
```

### Using Make

You can also use the Makefile for easier execution:

```bash
# Case-insensitive search (default)
make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=your_token run

# Case-sensitive search
make AZDO_ORG=https://dev.azure.com/myorg AZDO_PROJECT=MyProject AZDO_PAT=your_token CASE_SENSITIVE=true run
```

### Interactive Mode

Run without arguments to enter details interactively:
```bash
python azdo_scraper.py
```

You'll be prompted for all parameters including case-sensitive search option.

## Output

The application will:
1. Show progress updates as it searches each artifact type
2. Display a summary of results in the console organized by type
3. Automatically save results to a timestamped markdown file (e.g., `azdo_search_results_20251028_132020.md`)
4. Include direct links, matching keywords, and metadata for each result

### Console Output

Example console output:
```
================================================================================
SEARCH RESULTS
================================================================================

Total results found: 42

--------------------------------------------------------------------------------
REPOSITORY (5 results)
--------------------------------------------------------------------------------

  📄 MyApp
  🔗 Direct Link: https://dev.azure.com/myorg/MyProject/_git/MyApp
  🔍 Keywords: api, database
  ℹ️  Details: default_branch: refs/heads/main

--------------------------------------------------------------------------------
WORKITEM (15 results)
--------------------------------------------------------------------------------

  📄 User Story #1234: Implement authentication
  🔗 Direct Link: https://dev.azure.com/myorg/MyProject/_workitems/edit/1234
  🔍 Keywords: authentication
  ℹ️  Details: type: User Story, state: Active, assigned_to: John Doe
```

### Markdown Report

Each search automatically generates a markdown report with:
- Search metadata (timestamp, organization, project, keywords, case-sensitivity)
- Table of contents with result counts by type
- Detailed sections for each artifact type with clickable links
- Complete metadata for each result

**Report filename format:** `azdo_search_results_YYYYMMDD_HHMMSS.md`

**Example report structure:**
```markdown
# Azure DevOps Search Results

**Generated:** 2025-10-28 13:20:20
**Organization:** https://dev.azure.com/myorg
**Project:** MyProject
**Keywords:** authentication, api, database
**Case Sensitive:** No
**Total Results:** 42

## Table of Contents
- [Repository](#repository) (5 results)
- [Workitem](#workitem) (15 results)
...
```

## Performance

The application uses asynchronous operations to search multiple artifact types concurrently, making it highly performant even with large projects and many keywords.

## Limitations

- Build search is limited to the 100 most recent builds for performance
- Repository content search requires additional Azure DevOps Search API setup for full-text search
- The free version of Azure DevOps may have API rate limits
- Generated markdown reports are saved locally and excluded from version control (via `.gitignore`)

## Troubleshooting

- **Authentication Error**: Ensure your PAT token has the correct permissions
- **Project Not Found**: Verify the project name and organization URL are correct
- **No Results**: Check that keywords match content in your Azure DevOps project
- **API Rate Limiting**: If you encounter rate limits, try reducing the number of keywords or implementing delays
- **Markdown Report Not Found**: Check the current directory for files matching `azdo_search_results_*.md`

## License

MIT License
