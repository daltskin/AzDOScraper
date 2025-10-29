#!/usr/bin/env python3
"""
Unit tests for Azure DevOps Artifact Scraper
"""

import unittest
from unittest.mock import Mock, patch, AsyncMock
from datetime import datetime

from azdo_scraper import (
    AzureDevOpsSearcher,
    SearchResult,
    load_keywords,
    progress_printer,
)


class TestSearchResult(unittest.TestCase):
    """Test SearchResult dataclass"""

    def test_search_result_creation(self):
        """Test creating a SearchResult object"""
        result = SearchResult(
            type="WorkItem",
            name="Bug #123: Test bug",
            project="TestProject",
            url="https://dev.azure.com/org/project/_workitems/edit/123",
            matches=["test", "bug"],
            details={"id": 123, "state": "Active"},
        )

        self.assertEqual(result.type, "WorkItem")
        self.assertEqual(result.name, "Bug #123: Test bug")
        self.assertEqual(result.project, "TestProject")
        self.assertIn("test", result.matches)
        self.assertEqual(result.details["id"], 123)


class TestAzureDevOpsSearcherInit(unittest.TestCase):
    """Test AzureDevOpsSearcher initialization"""

    @patch("azdo_scraper.Connection")
    def test_initialization(self, mock_connection):
        """Test searcher initialization with default parameters"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat_token",
        )

        self.assertEqual(searcher.organization_url,
                         "https://dev.azure.com/testorg")
        self.assertEqual(searcher.project, "TestProject")
        self.assertEqual(searcher.pat, "test_pat_token")
        self.assertFalse(searcher.case_sensitive)
        self.assertFalse(searcher.debug)
        self.assertFalse(searcher.all_branches)

    @patch("azdo_scraper.Connection")
    def test_initialization_with_flags(self, mock_connection):
        """Test searcher initialization with custom flags"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat_token",
            case_sensitive=True,
            debug=True,
            all_branches=True,
        )

        self.assertTrue(searcher.case_sensitive)
        self.assertTrue(searcher.debug)
        self.assertTrue(searcher.all_branches)


class TestContainsKeyword(unittest.TestCase):
    """Test _contains_keyword method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher_case_sensitive = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
            case_sensitive=True,
        )

        self.searcher_case_insensitive = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
            case_sensitive=False,
        )

    def test_case_sensitive_exact_match(self):
        """Test case-sensitive search with exact match"""
        self.assertTrue(self.searcher_case_sensitive._contains_keyword(
            "Hello World", "Hello"))
        self.assertFalse(self.searcher_case_sensitive._contains_keyword(
            "Hello World", "hello"))

    def test_case_insensitive_match(self):
        """Test case-insensitive search"""
        self.assertTrue(self.searcher_case_insensitive._contains_keyword(
            "Hello World", "hello"))
        self.assertTrue(self.searcher_case_insensitive._contains_keyword(
            "Hello World", "WORLD"))
        self.assertTrue(self.searcher_case_insensitive._contains_keyword(
            "Hello World", "HeLLo"))

    def test_partial_match(self):
        """Test partial string matching"""
        self.assertTrue(
            self.searcher_case_insensitive._contains_keyword("Testing123", "test"))
        self.assertTrue(
            self.searcher_case_sensitive._contains_keyword("Testing123", "Test"))


class TestCheckSearchApiAvailable(unittest.TestCase):
    """Test _check_search_api_available method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    def test_search_api_available(self):
        """Test when Search API is available"""
        mock_response = Mock()
        self.searcher.search_client.fetch_code_search_results = Mock(
            return_value=mock_response)

        result = self.searcher._check_search_api_available()

        self.assertTrue(result)
        self.searcher.search_client.fetch_code_search_results.assert_called_once()

    def test_search_api_unavailable(self):
        """Test when Search API is not available"""
        self.searcher.search_client.fetch_code_search_results = Mock(
            side_effect=Exception("API not available"))

        result = self.searcher._check_search_api_available()

        self.assertFalse(result)


class TestSearchCodeWithSearchApi(unittest.IsolatedAsyncioTestCase):
    """Test _search_code_with_search_api method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_api_success(self):
        """Test successful Search API call"""
        # Mock response
        mock_result = Mock()
        mock_result.repository.name = "TestRepo"
        mock_result.project.name = "TestProject"
        mock_result.path = "/src/test.py"
        mock_result.versions = [Mock(branch_name="main")]

        mock_response = Mock()
        mock_response.results = [mock_result]

        self.searcher.search_client.fetch_code_search_results = Mock(
            return_value=mock_response)
        self.searcher.git_client.get_repositories = Mock(return_value=[])

        result = await self.searcher._search_code_with_search_api(["test"], None)

        self.assertTrue(result)
        self.assertGreater(len(self.searcher.results["RepositoryFile"]), 0)

    async def test_search_api_no_results(self):
        """Test Search API with no results"""
        mock_response = Mock()
        mock_response.results = []

        self.searcher.search_client.fetch_code_search_results = Mock(
            return_value=mock_response)

        messages = []

        def callback(msg):
            messages.append(msg)

        result = await self.searcher._search_code_with_search_api(["nonexistent"], callback)

        self.assertTrue(result)
        self.assertIn("No results found", " ".join(messages))

    async def test_search_api_error(self):
        """Test Search API error handling"""
        self.searcher.search_client.fetch_code_search_results = Mock(
            side_effect=Exception("API Error"))

        messages = []

        def callback(msg):
            messages.append(msg)

        result = await self.searcher._search_code_with_search_api(["test"], callback)

        self.assertFalse(result)
        self.assertTrue(any("error" in msg.lower() for msg in messages))


class TestSearchRepositories(unittest.IsolatedAsyncioTestCase):
    """Test search_repositories method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_repositories_with_search_api(self):
        """Test repository search using Search API"""
        self.searcher._check_search_api_available = Mock(return_value=True)
        self.searcher._search_code_with_search_api = AsyncMock(
            return_value=True)

        await self.searcher.search_repositories(["test"], None)

        self.searcher._search_code_with_search_api.assert_called_once()

    async def test_search_repositories_fallback(self):
        """Test repository search fallback to direct search"""
        self.searcher._check_search_api_available = Mock(return_value=False)
        self.searcher.git_client.get_repositories = Mock(return_value=[])

        await self.searcher.search_repositories(["test"], None)

        self.searcher.git_client.get_repositories.assert_called_once()


class TestSearchCommitHistory(unittest.IsolatedAsyncioTestCase):
    """Test search_commit_history method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_commits(self):
        """Test searching commit history"""
        mock_repo = Mock()
        mock_repo.id = "repo123"
        mock_repo.name = "TestRepo"
        mock_repo.default_branch = "refs/heads/main"

        mock_commit = Mock()
        mock_commit.commit_id = "abc123def456"
        mock_commit.comment = "This is a test commit"
        mock_commit.author = Mock()
        mock_commit.author.name = "Test User"
        mock_commit.author.email = "test@example.com"
        mock_commit.author.date = datetime.now()

        self.searcher.git_client.get_repositories = Mock(
            return_value=[mock_repo])
        self.searcher.git_client.get_commits = Mock(return_value=[mock_commit])

        await self.searcher.search_commit_history(["test"], None)

        self.assertGreater(len(self.searcher.results["Commit"]), 0)
        result = self.searcher.results["Commit"][0]
        self.assertIn("test", result.matches)

    async def test_search_commits_by_author(self):
        """Test searching commits by author name"""
        mock_repo = Mock()
        mock_repo.id = "repo123"
        mock_repo.name = "TestRepo"
        mock_repo.default_branch = "refs/heads/main"

        mock_commit = Mock()
        mock_commit.commit_id = "abc123def456"
        mock_commit.comment = "Some commit"
        mock_commit.author = Mock()
        mock_commit.author.name = "John Doe"
        mock_commit.author.email = "john@example.com"
        mock_commit.author.date = datetime.now()

        self.searcher.git_client.get_repositories = Mock(
            return_value=[mock_repo])
        self.searcher.git_client.get_commits = Mock(return_value=[mock_commit])

        await self.searcher.search_commit_history(["John"], None)

        self.assertGreater(len(self.searcher.results["Commit"]), 0)


class TestSearchWorkItems(unittest.IsolatedAsyncioTestCase):
    """Test search_work_items method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_work_items(self):
        """Test searching work items"""
        mock_wi_ref = Mock()
        mock_wi_ref.id = 123

        mock_query_result = Mock()
        mock_query_result.work_items = [mock_wi_ref]

        mock_work_item = Mock()
        mock_work_item.id = 123
        mock_work_item.fields = {
            "System.WorkItemType": "Bug",
            "System.Title": "Test Bug",
            "System.State": "Active",
            "System.Description": "This is a test bug",
        }

        self.searcher.work_item_client.query_by_wiql = Mock(
            return_value=mock_query_result)
        self.searcher.work_item_client.get_work_items = Mock(
            return_value=[mock_work_item])

        await self.searcher.search_work_items(["test"], None)

        self.assertGreater(len(self.searcher.results["WorkItem"]), 0)
        result = self.searcher.results["WorkItem"][0]
        self.assertIn("test", result.matches)


class TestSearchPipelines(unittest.IsolatedAsyncioTestCase):
    """Test search_pipelines method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_pipelines(self):
        """Test searching pipelines"""
        mock_pipeline = Mock()
        mock_pipeline.id = 1
        mock_pipeline.name = "Test Pipeline"
        mock_pipeline.path = "/pipelines/test"
        mock_pipeline.type = "build"
        mock_pipeline.quality = "definition"

        self.searcher.build_client.get_definitions = Mock(
            return_value=[mock_pipeline])

        await self.searcher.search_pipelines(["test"], None)

        self.assertGreater(len(self.searcher.results["Pipeline"]), 0)
        result = self.searcher.results["Pipeline"][0]
        self.assertIn("test", result.matches)


class TestSearchBuilds(unittest.IsolatedAsyncioTestCase):
    """Test search_builds method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_builds(self):
        """Test searching builds"""
        mock_build = Mock()
        mock_build.id = 1
        mock_build.build_number = "20231201.1"
        mock_build.definition = Mock()
        mock_build.definition.name = "Test Build"
        mock_build.source_branch = "refs/heads/main"
        mock_build.status = "completed"
        mock_build.result = "succeeded"
        mock_build.start_time = datetime.now()
        mock_build._links = Mock()
        mock_build._links.additional_properties = {
            "web": {"href": "http://test.com"}}

        self.searcher.build_client.get_builds = Mock(return_value=[mock_build])

        await self.searcher.search_builds(["test"], None)

        self.assertGreater(len(self.searcher.results["Build"]), 0)


class TestGetSortedResults(unittest.TestCase):
    """Test get_sorted_results method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    def test_deduplication(self):
        """Test that duplicate results are removed"""
        # Add duplicate results
        result1 = SearchResult(
            type="WorkItem",
            name="Bug #123",
            project="TestProject",
            url="http://test.com/123",
            matches=["test"],
            details={},
        )
        result2 = SearchResult(
            type="WorkItem",
            name="Bug #123",
            project="TestProject",
            url="http://test.com/123",
            matches=["test"],
            details={},
        )

        self.searcher.results["WorkItem"] = [result1, result2]

        sorted_results = self.searcher.get_sorted_results()

        # Should only have one result after deduplication
        self.assertEqual(len(sorted_results["WorkItem"]), 1)

    def test_sorting(self):
        """Test that results are sorted by name"""
        result1 = SearchResult(
            type="WorkItem", name="Bug #123", project="TestProject", url="http://test.com/123", matches=["test"], details={}
        )
        result2 = SearchResult(
            type="WorkItem", name="Bug #100", project="TestProject", url="http://test.com/100", matches=["test"], details={}
        )
        result3 = SearchResult(
            type="WorkItem", name="Bug #200", project="TestProject", url="http://test.com/200", matches=["test"], details={}
        )

        self.searcher.results["WorkItem"] = [result1, result2, result3]

        sorted_results = self.searcher.get_sorted_results()

        names = [r.name for r in sorted_results["WorkItem"]]
        self.assertEqual(names, ["Bug #100", "Bug #123", "Bug #200"])


class TestLoadKeywords(unittest.TestCase):
    """Test load_keywords function"""

    @patch("builtins.open", unittest.mock.mock_open(read_data="keyword1\nkeyword2\n# comment\n\nkeyword3\n"))
    def test_load_keywords_from_file(self):
        """Test loading keywords from file"""
        keywords = load_keywords("test.txt")

        self.assertEqual(len(keywords), 3)
        self.assertIn("keyword1", keywords)
        self.assertIn("keyword2", keywords)
        self.assertIn("keyword3", keywords)
        self.assertNotIn("# comment", keywords)

    @patch("builtins.open", side_effect=FileNotFoundError())
    def test_load_keywords_file_not_found(self, mock_open):
        """Test loading keywords when file doesn't exist"""
        keywords = load_keywords("nonexistent.txt")

        self.assertEqual(len(keywords), 0)


class TestProgressPrinter(unittest.TestCase):
    """Test progress_printer function"""

    @patch("builtins.print")
    def test_progress_printer(self, mock_print):
        """Test progress printer output"""
        progress_printer("Test message")

        mock_print.assert_called_once()
        call_args = str(mock_print.call_args)
        self.assertIn("Test message", call_args)


class TestSearchAll(unittest.IsolatedAsyncioTestCase):
    """Test search_all method"""

    @patch("azdo_scraper.Connection")
    def setUp(self, mock_connection):
        """Set up test fixtures"""
        mock_conn_instance = Mock()
        mock_connection.return_value = mock_conn_instance

        self.searcher = AzureDevOpsSearcher(
            organization_url="https://dev.azure.com/testorg",
            project="TestProject",
            pat="test_pat",
        )

    async def test_search_all(self):
        """Test searching all artifact types"""
        # Mock all search methods
        self.searcher.search_repositories = AsyncMock()
        self.searcher.search_commit_history = AsyncMock()
        self.searcher.search_work_items = AsyncMock()
        self.searcher.search_work_item_history = AsyncMock()
        self.searcher.search_pipelines = AsyncMock()
        self.searcher.search_builds = AsyncMock()
        self.searcher.search_wikis = AsyncMock()

        await self.searcher.search_all(["test"], None)

        # Verify all search methods were called
        self.searcher.search_repositories.assert_called_once()
        self.searcher.search_commit_history.assert_called_once()
        self.searcher.search_work_items.assert_called_once()
        self.searcher.search_work_item_history.assert_called_once()
        self.searcher.search_pipelines.assert_called_once()
        self.searcher.search_builds.assert_called_once()
        self.searcher.search_wikis.assert_called_once()

        # Verify timing was recorded
        self.assertIsNotNone(self.searcher.scan_start_time)
        self.assertIsNotNone(self.searcher.scan_end_time)


if __name__ == "__main__":
    unittest.main()
