"""Specialized search engines for code, docs, packages, and technical content."""

import asyncio
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Set
from urllib.parse import quote_plus, urlencode, urlparse

from playwright.async_api import Page

from ..browser.manager import browser_manager
from ..browser.actions import BrowserAction, BrowserActionType, execute_browser_steps
from ..config import settings
from ..utils import rate_limit_manager

logger = logging.getLogger(__name__)


@dataclass
class SpecializedEngine:
    """A specialized search engine for specific content types."""
    engine_id: str
    name: str
    category: str  # code, docs, packages, articles, academic, community, api
    base_url: str
    search_path: str
    query_param: str
    wait_for_selector: str
    result_container_selector: str
    result_selectors: Dict[str, str]
    pagination_selector: Optional[str] = None
    pagination_type: str = "next_button"
    max_pages: int = 3
    rate_limit_rpm: int = 20
    requires_auth: bool = False
    auth_type: str = ""  # token, basic, none
    custom_headers: Dict[str, str] = field(default_factory=dict)
    supports_filters: List[str] = field(default_factory=list)
    description: str = ""


# Specialized Search Engines
SPECIALIZED_ENGINES = {
    # === CODE REPOSITORIES ===
    "github": SpecializedEngine(
        engine_id="github",
        name="GitHub",
        category="code",
        base_url="https://github.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".repo-list, .code-list, .issue-list",
        result_container_selector=".repo-list-item, .code-list-item, .issue-row",
        result_selectors={
            "title": "h3 a, .f4 a, .markdown-title",
            "url": "h3 a, .f4 a",
            "snippet": ".text-gray, .description, .markdown-body",
            "metadata": ".f6, .repo-stats, .mr-3",
            "language": "[itemprop='programmingLanguage'], .language-color + span",
            "stars": ".stargazers, [aria-label*='star']",
            "forks": "[aria-label*='fork']",
        },
        pagination_selector="a.next_page, a[rel='next']",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=True,
        auth_type="token",
        supports_filters=["language", "stars", "forks", "created", "pushed", "license", "topic", "user", "org", "repo", "path", "extension", "size"],
        description="GitHub code, repositories, issues, PRs, wikis, commits",
    ),
    "github_code": SpecializedEngine(
        engine_id="github_code",
        name="GitHub Code Search",
        category="code",
        base_url="https://github.com",
        search_path="/search/code",
        query_param="q",
        wait_for_selector=".code-list",
        result_container_selector=".code-list-item",
        result_selectors={
            "title": ".f4 a, .code-list-item-title",
            "url": ".f4 a",
            "snippet": ".code-snippet, .blob-code",
            "metadata": ".text-gray, .repository-name",
            "language": ".language-color + span",
            "repo": ".text-gray a",
        },
        pagination_selector="a.next_page",
        max_pages=3,
        rate_limit_rpm=20,
        requires_auth=True,
        auth_type="token",
        supports_filters=["language", "repo", "user", "org", "path", "extension", "filename", "size"],
        description="GitHub code search across all public repositories",
    ),
    "gitlab": SpecializedEngine(
        engine_id="gitlab",
        name="GitLab",
        category="code",
        base_url="https://gitlab.com",
        search_path="/search",
        query_param="search",
        wait_for_selector=".search-results, .project-results",
        result_container_selector=".project-row, .group-row, .snippet-row",
        result_selectors={
            "title": ".project-name a, .group-name a",
            "url": ".project-name a, .group-name a",
            "snippet": ".project-description, .group-description",
            "metadata": ".project-meta, .group-meta",
            "stars": ".star-count",
            "visibility": ".visibility-text",
        },
        pagination_selector=".pagination a.next, a[rel='next']",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=True,
        auth_type="token",
        supports_filters=["group", "project", "visibility", "archived", "sort"],
        description="GitLab projects, groups, snippets, issues, merge requests",
    ),
    "bitbucket": SpecializedEngine(
        engine_id="bitbucket",
        name="Bitbucket",
        category="code",
        base_url="https://bitbucket.org",
        search_path="/repo/all",
        query_param="name",
        wait_for_selector=".repo-list",
        result_container_selector=".repo-card",
        result_selectors={
            "title": ".repo-name a",
            "url": ".repo-name a",
            "snippet": ".repo-description",
            "metadata": ".repo-meta",
            "language": ".repo-language",
        },
        pagination_selector=".pagination a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["language", "owner", "fork_policy"],
        description="Bitbucket repositories",
    ),
    "sourcegraph": SpecializedEngine(
        engine_id="sourcegraph",
        name="Sourcegraph",
        category="code",
        base_url="https://sourcegraph.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".file-result, .repo-result",
        result_selectors={
            "title": ".file-path, .repo-name",
            "url": "a[href*='/blob/'], a[href*='/tree/']",
            "snippet": ".match-lines, .code-snippet",
            "metadata": ".repo-link, .file-meta",
            "language": ".language-badge",
        },
        pagination_selector="button:has-text('More'), a[rel='next']",
        max_pages=2,
        rate_limit_rpm=15,
        requires_auth=False,
        supports_filters=["repo", "file", "lang", "case", "regex", "commit"],
        description="Universal code search across GitHub, GitLab, Bitbucket",
    ),
    "grepapp": SpecializedEngine(
        engine_id="grepapp",
        name="GrepApp",
        category="code",
        base_url="https://grep.app",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result-item",
        result_selectors={
            "title": ".file-path a",
            "url": ".file-path a",
            "snippet": ".code-preview",
            "metadata": ".repo-info",
            "language": ".lang-badge",
        },
        pagination_selector="a.next-page",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["lang", "repo", "path", "case"],
        description="Search code across 500k+ GitHub repositories",
    ),
    "searchcode": SpecializedEngine(
        engine_id="searchcode",
        name="Searchcode",
        category="code",
        base_url="https://searchcode.com",
        search_path="/",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result",
        result_selectors={
            "title": ".result-title a",
            "url": ".result-title a",
            "snippet": ".result-snippet",
            "metadata": ".result-meta",
            "language": ".language",
            "lines": ".loc",
        },
        pagination_selector=".pagination a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["lang", "loc", "repo"],
        description="Search code across 20B+ lines from multiple sources",
    ),

    # === PACKAGE REGISTRIES ===
    "npm": SpecializedEngine(
        engine_id="npm",
        name="npm Registry",
        category="packages",
        base_url="https://www.npmjs.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".package-link",
        result_selectors={
            "title": ".package-name",
            "url": "a.package-link",
            "snippet": ".package-description",
            "metadata": ".package-meta",
            "version": ".version",
            "downloads": ".downloads",
            "license": ".license",
        },
        pagination_selector="a[rel='next'], .pagination-next",
        max_pages=3,
        rate_limit_rpm=60,
        requires_auth=False,
        supports_filters=["keywords", "author", "maintainer", "scope", "dependents", "dependents_count"],
        description="npm packages with versions, downloads, dependencies",
    ),
    "pypi": SpecializedEngine(
        engine_id="pypi",
        name="PyPI",
        category="packages",
        base_url="https://pypi.org",
        search_path="/search",
        query_param="q",
        wait_for_selector=".package-snippet",
        result_container_selector=".package-snippet",
        result_selectors={
            "title": ".package-snippet__name",
            "url": ".package-snippet__name a",
            "snippet": ".package-snippet__description",
            "metadata": ".package-snippet__metadata",
            "version": ".package-snippet__version",
            "license": ".package-snippet__license",
        },
        pagination_selector="a[rel='next'], .button-group__button--next",
        max_pages=3,
        rate_limit_rpm=60,
        requires_auth=False,
        supports_filters=["framework", "license", "status", "programming_language"],
        description="Python packages from PyPI",
    ),
    "cargo": SpecializedEngine(
        engine_id="cargo",
        name="crates.io",
        category="packages",
        base_url="https://crates.io",
        search_path="/search",
        query_param="q",
        wait_for_selector=".crate-row",
        result_container_selector=".crate-row",
        result_selectors={
            "title": ".crate-name a",
            "url": ".crate-name a",
            "snippet": ".crate-description",
            "metadata": ".crate-meta",
            "version": ".crate-version",
            "downloads": ".crate-downloads",
        },
        pagination_selector="a[rel='next']",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["keyword", "category"],
        description="Rust crates from crates.io",
    ),
    "maven": SpecializedEngine(
        engine_id="maven",
        name="Maven Central",
        category="packages",
        base_url="https://search.maven.org",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".result-item",
        result_selectors={
            "title": ".artifact-link",
            "url": ".artifact-link",
            "snippet": ".description",
            "metadata": ".group-artifact",
            "version": ".version",
        },
        pagination_selector="a.next",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["g", "a", "v", "p", "l", "c"],
        description="Maven artifacts from Central Repository",
    ),
    "nuget": SpecializedEngine(
        engine_id="nuget",
        name="NuGet",
        category="packages",
        base_url="https://www.nuget.org",
        search_path="/packages",
        query_param="q",
        wait_for_selector=".package-list",
        result_container_selector=".package-item",
        result_selectors={
            "title": ".package-title a",
            "url": ".package-title a",
            "snippet": ".package-description",
            "metadata": ".package-meta",
            "version": ".version-badge",
            "downloads": ".download-count",
        },
        pagination_selector=".pagination a.next",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["framework", "tag", "author"],
        description=".NET packages from NuGet Gallery",
    ),

    # === DOCUMENTATION ===
    "readthedocs": SpecializedEngine(
        engine_id="readthedocs",
        name="Read the Docs",
        category="docs",
        base_url="https://readthedocs.org",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".project-item",
        result_selectors={
            "title": ".project-name a",
            "url": ".project-name a",
            "snippet": ".project-description",
            "metadata": ".project-meta",
            "language": ".project-language",
            "version": ".version-badge",
        },
        pagination_selector="a[rel='next']",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["language", "version", "tag"],
        description="Documentation projects hosted on Read the Docs",
    ),
    "gitbook": SpecializedEngine(
        engine_id="gitbook",
        name="GitBook",
        category="docs",
        base_url="https://www.gitbook.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".book-item",
        result_selectors={
            "title": ".book-title",
            "url": "a.book-link",
            "snippet": ".book-description",
            "metadata": ".book-meta",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=15,
        requires_auth=False,
        supports_filters=["category", "language"],
        description="GitBook documentation and books",
    ),
    "devdocs": SpecializedEngine(
        engine_id="devdocs",
        name="DevDocs",
        category="docs",
        base_url="https://devdocs.io",
        search_path="/",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".result-item",
        result_selectors={
            "title": ".result-title",
            "url": ".result-link",
            "snippet": ".result-snippet",
            "metadata": ".result-meta",
        },
        pagination_selector="a.next",
        max_pages=1,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["docset", "version"],
        description="Offline documentation browser for 400+ APIs",
    ),

    # === TECHNICAL ARTICLES ===
    "medium": SpecializedEngine(
        engine_id="medium",
        name="Medium",
        category="articles",
        base_url="https://medium.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".postArticle",
        result_selectors={
            "title": "h3, h2, .graf--title",
            "url": "a[href*='/@']",
            "snippet": ".graf--p, .graf--excerpt",
            "metadata": ".meta, .readingTime",
            "author": ".author-link",
            "claps": ".js-multirecommendCountButton",
        },
        pagination_selector="button:has-text('Show more'), .load-more",
        max_pages=3,
        rate_limit_rpm=15,
        requires_auth=False,
        supports_filters=["tag", "author", "publication", "date"],
        description="Medium articles and publications",
    ),
    "devto": SpecializedEngine(
        engine_id="devto",
        name="DEV Community",
        category="articles",
        base_url="https://dev.to",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results",
        result_container_selector=".crayons-story",
        result_selectors={
            "title": ".crayons-story__title a",
            "url": ".crayons-story__title a",
            "snippet": ".crayons-story__excerpt",
            "metadata": ".crayons-story__meta",
            "author": ".crayons-story__author a",
            "reactions": ".crayons-story__reactions",
            "tags": ".crayons-tag",
        },
        pagination_selector="a[rel='next'], .pagination-next",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["tag", "author", "type", "state"],
        description="Developer articles and tutorials",
    ),
    "hashnode": SpecializedEngine(
        engine_id="hashnode",
        name="Hashnode",
        category="articles",
        base_url="https://hashnode.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".blog-post-card",
        result_selectors={
            "title": ".post-title a",
            "url": ".post-title a",
            "snippet": ".post-excerpt",
            "metadata": ".post-meta",
            "author": ".author-name",
            "reads": ".read-count",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["tag", "author", "domain"],
        description="Developer blogs on Hashnode",
    ),
    "freecodecamp": SpecializedEngine(
        engine_id="freecodecamp",
        name="freeCodeCamp",
        category="articles",
        base_url="https://www.freecodecamp.org",
        search_path="/news/search",
        query_param="query",
        wait_for_selector=".posts-list",
        result_container_selector=".post-card",
        result_selectors={
            "title": ".post-title a",
            "url": ".post-title a",
            "snippet": ".post-excerpt",
            "metadata": ".post-meta",
            "author": ".author-name",
            "read_time": ".read-time",
        },
        pagination_selector="a.next-page",
        max_pages=2,
        rate_limit_rpm=15,
        requires_auth=False,
        supports_filters=["tag", "author"],
        description="freeCodeCamp technical articles",
    ),

    # === COMMUNITY & Q&A ===
    "stackoverflow": SpecializedEngine(
        engine_id="stackoverflow",
        name="Stack Overflow",
        category="community",
        base_url="https://stackoverflow.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results, #questions",
        result_container_selector=".s-post-summary",
        result_selectors={
            "title": ".s-link",
            "url": ".s-link",
            "snippet": ".s-post-summary--content-excerpt",
            "metadata": ".s-post-summary--meta",
            "votes": ".s-post-summary--stats-item__emphasized",
            "answers": ".s-post-summary--stats-item:has-text('answer')",
            "tags": ".s-tag",
            "views": ".s-post-summary--stats-item:has-text('view')",
        },
        pagination_selector="a[rel='next'], .s-pagination--item.next",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["tag", "user", "score", "views", "answers", "isaccepted", "closed", "created"],
        description="Programming Q&A from Stack Overflow",
    ),
    "stackexchange": SpecializedEngine(
        engine_id="stackexchange",
        name="Stack Exchange",
        category="community",
        base_url="https://stackexchange.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".result-item",
        result_selectors={
            "title": ".result-link",
            "url": ".result-link",
            "snippet": ".excerpt",
            "metadata": ".site-info",
            "site": ".site-name",
            "votes": ".vote-count",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["site", "tag", "user"],
        description="Search across all Stack Exchange sites",
    ),
    "reddit_programming": SpecializedEngine(
        engine_id="reddit_programming",
        name="Reddit Programming",
        category="community",
        base_url="https://www.reddit.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".Post",
        result_selectors={
            "title": "h3 a, .PostTitle a",
            "url": "a[data-click-id='body']",
            "snippet": ".PostSnippet, .RichTextJSON-root",
            "metadata": ".PostMeta",
            "subreddit": ".SubredditName a",
            "author": ".AuthorName a",
            "upvotes": ".UpvoteCount",
            "comments": ".CommentCount",
        },
        pagination_selector="button:has-text('Next'), .pagination-next",
        max_pages=3,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["subreddit", "author", "flair", "time"],
        description="Reddit programming communities (r/programming, r/learnprogramming, etc.)",
    ),

    # === ACADEMIC ===
    "google_scholar": SpecializedEngine(
        engine_id="google_scholar",
        name="Google Scholar",
        category="academic",
        base_url="https://scholar.google.com",
        search_path="/scholar",
        query_param="q",
        wait_for_selector="#gs_res_ccl_mid",
        result_container_selector=".gs_ri",
        result_selectors={
            "title": ".gs_rt a",
            "url": ".gs_rt a",
            "snippet": ".gs_rs",
            "metadata": ".gs_a",
            "citations": ".gs_fl a:has-text('Cited')",
            "versions": ".gs_fl a:has-text('version')",
            "pdf": ".gs_or_ggsm a",
        },
        pagination_selector=".gs_nph+ a, button:has-text('Next')",
        max_pages=2,
        rate_limit_rpm=10,
        requires_auth=False,
        supports_filters=["year", "author", "journal", "citations"],
        description="Academic papers and citations",
    ),
    "semantic_scholar": SpecializedEngine(
        engine_id="semantic_scholar",
        name="Semantic Scholar",
        category="academic",
        base_url="https://www.semanticscholar.org",
        search_path="/search",
        query_param="q",
        wait_for_selector=".results-page",
        result_container_selector=".result-page-item",
        result_selectors={
            "title": ".result-title a",
            "url": ".result-title a",
            "snippet": ".result-snippet",
            "metadata": ".result-meta",
            "citations": ".citation-count",
            "authors": ".author-list",
            "venue": ".venue",
            "year": ".year",
        },
        pagination_selector="button:has-text('Next'), a[rel='next']",
        max_pages=2,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["year", "venue", "author", "field", "pdf"],
        description="AI-powered academic search with TLDR summaries",
    ),
    "arxiv": SpecializedEngine(
        engine_id="arxiv",
        name="arXiv",
        category="academic",
        base_url="https://arxiv.org",
        search_path="/search",
        query_param="query",
        wait_for_selector=".results",
        result_container_selector=".arxiv-result",
        result_selectors={
            "title": ".title a, .title",
            "url": ".title a, .list-title a",
            "snippet": ".abstract",
            "metadata": ".authors, .comments, .journal-ref",
            "categories": ".subjects",
            "submitted": ".dateline",
        },
        pagination_selector="a[rel='next']",
        max_pages=3,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["cat", "author", "title", "abstract", "year", "date"],
        description="Preprints in physics, mathematics, CS, etc.",
    ),
    "pubmed": SpecializedEngine(
        engine_id="pubmed",
        name="PubMed",
        category="academic",
        base_url="https://pubmed.ncbi.nlm.nih.gov",
        search_path="/",
        query_param="term",
        wait_for_selector=".search-results",
        result_container_selector=".docsum-wrap",
        result_selectors={
            "title": ".docsum-title",
            "url": ".docsum-title a",
            "snippet": ".docsum-snippet",
            "metadata": ".docsum-journal-citation",
            "authors": ".docsum-authors",
            "pmid": ".docsum-pmid",
        },
        pagination_selector="a.next-page",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["date", "author", "journal", "mesh", "publication_type"],
        description="Biomedical literature from MEDLINE",
    ),

    # === API DOCUMENTATION ===
    "rapidapi": SpecializedEngine(
        engine_id="rapidapi",
        name="RapidAPI Hub",
        category="api",
        base_url="https://rapidapi.com",
        search_path="/search",
        query_param="query",
        wait_for_selector=".search-results",
        result_container_selector=".api-card",
        result_selectors={
            "title": ".api-name",
            "url": "a.api-link",
            "snippet": ".api-description",
            "metadata": ".api-meta",
            "category": ".api-category",
            "latency": ".latency",
            "uptime": ".uptime",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["category", "latency", "price", "rating"],
        description="API marketplace with 40,000+ APIs",
    ),
    "publicapis": SpecializedEngine(
        engine_id="publicapis",
        name="Public APIs",
        category="api",
        base_url="https://api.publicapis.org",
        search_path="/entries",
        query_param="",
        wait_for_selector=".entries-table",
        result_container_selector="tr.entry-row",
        result_selectors={
            "title": "td.name a",
            "url": "td.name a",
            "snippet": "td.description",
            "metadata": "td.category, td.auth, td.https, td.cors",
            "link": "td.link a",
        },
        pagination_selector="",
        max_pages=1,
        rate_limit_rpm=60,
        requires_auth=False,
        supports_filters=["category", "auth", "https", "cors"],
        description="Free public APIs collection",
    ),
    "postman": SpecializedEngine(
        engine_id="postman",
        name="Postman API Network",
        category="api",
        base_url="https://www.postman.com",
        search_path="/search",
        query_param="query",
        wait_for_selector=".search-results",
        result_container_selector=".api-card",
        result_selectors={
            "title": ".api-name",
            "url": "a.api-link",
            "snippet": ".api-description",
            "metadata": ".api-meta",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["category", "type"],
        description="Postman public API workspaces",
    ),

    # === SECURITY & VULNERABILITIES ===
    "cve": SpecializedEngine(
        engine_id="cve",
        name="CVE / NVD",
        category="security",
        base_url="https://nvd.nist.gov",
        search_path="/vuln/search",
        query_param="query",
        wait_for_selector=".search-results",
        result_container_selector=".vuln-row",
        result_selectors={
            "title": ".vuln-id a",
            "url": ".vuln-id a",
            "snippet": ".vuln-description",
            "metadata": ".vuln-meta",
            "cvss": ".cvss-score",
            "published": ".published-date",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["cvss", "date", "product", "vendor", "version"],
        description="National Vulnerability Database",
    ),
    "github_advisory": SpecializedEngine(
        engine_id="github_advisory",
        name="GitHub Security Advisories",
        category="security",
        base_url="https://github.com",
        search_path="/advisories",
        query_param="query",
        wait_for_selector=".advisory-list",
        result_container_selector=".advisory-item",
        result_selectors={
            "title": ".advisory-title a",
            "url": ".advisory-title a",
            "snippet": ".advisory-description",
            "metadata": ".advisory-meta",
            "severity": ".severity-badge",
            "cve": ".cve-id",
            "affected": ".affected-packages",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=30,
        requires_auth=True,
        auth_type="token",
        supports_filters=["severity", "ecosystem", "package", "cve"],
        description="GitHub Security Advisories Database",
    ),

    # === CONTAINER & DEPLOYMENT ===
    "dockerhub": SpecializedEngine(
        engine_id="dockerhub",
        name="Docker Hub",
        category="containers",
        base_url="https://hub.docker.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".search-results",
        result_container_selector=".image-result",
        result_selectors={
            "title": ".image-name",
            "url": "a.image-link",
            "snippet": ".image-description",
            "metadata": ".image-meta",
            "pulls": ".pull-count",
            "stars": ".star-count",
            "official": ".official-badge",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=30,
        requires_auth=False,
        supports_filters=["official", "verified", "architecture", "os"],
        description="Docker container images",
    ),
    "quay": SpecializedEngine(
        engine_id="quay",
        name="Quay.io",
        category="containers",
        base_url="https://quay.io",
        search_path="/search",
        query_param="query",
        wait_for_selector=".repository-list",
        result_container_selector=".repo-item",
        result_selectors={
            "title": ".repo-name",
            "url": "a.repo-link",
            "snippet": ".repo-description",
            "metadata": ".repo-meta",
        },
        pagination_selector="a.next",
        max_pages=2,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=["visibility", "namespace"],
        description="Red Hat container registry",
    ),

    # === OTHER TECHNICAL ===
    "awesome_lists": SpecializedEngine(
        engine_id="awesome_lists",
        name="Awesome Lists (GitHub)",
        category="curated",
        base_url="https://github.com",
        search_path="/search",
        query_param="q",
        wait_for_selector=".repo-list",
        result_container_selector=".repo-list-item",
        result_selectors={
            "title": "h3 a",
            "url": "h3 a",
            "snippet": ".text-gray",
            "metadata": ".f6",
            "stars": "[aria-label*='star']",
        },
        pagination_selector="a.next_page",
        max_pages=2,
        rate_limit_rpm=30,
        requires_auth=True,
        auth_type="token",
        supports_filters=["topic:awesome", "stars", "language"],
        description="Curated awesome lists on GitHub",
    ),
    "roadmap_sh": SpecializedEngine(
        engine_id="roadmap_sh",
        name="roadmap.sh",
        category="learning",
        base_url="https://roadmap.sh",
        search_path="/search",
        query_param="q",
        wait_for_selector=".roadmap-cards",
        result_container_selector=".roadmap-card",
        result_selectors={
            "title": ".card-title",
            "url": "a.card-link",
            "snippet": ".card-description",
            "metadata": ".card-meta",
        },
        pagination_selector="",
        max_pages=1,
        rate_limit_rpm=20,
        requires_auth=False,
        supports_filters=[],
        description="Developer roadmaps and learning paths",
    ),
}


class SpecializedSearchAutomator:
    """Automates search across specialized technical engines."""

    def __init__(self):
        self.engines = SPECIALIZED_ENGINES.copy()
        self._semaphore: Optional[asyncio.Semaphore] = None

    def get_engine(self, engine_id: str) -> Optional[SpecializedEngine]:
        return self.engines.get(engine_id)

    def list_engines(self, category: Optional[str] = None) -> List[Dict[str, Any]]:
        engines = []
        for engine in self.engines.values():
            if category is None or engine.category == category:
                engines.append({
                    "engine_id": engine.engine_id,
                    "name": engine.name,
                    "category": engine.category,
                    "description": engine.description,
                    "rate_limit_rpm": engine.rate_limit_rpm,
                    "max_pages": engine.max_pages,
                    "requires_auth": engine.requires_auth,
                    "supports_filters": engine.supports_filters,
                })
        return engines

    def get_categories(self) -> List[str]:
        return sorted(set(e.category for e in self.engines.values()))

    async def search_engine(
        self,
        engine_id: str,
        query: str,
        max_pages: Optional[int] = None,
        max_results_per_page: int = 10,
        session_id: Optional[str] = None,
        filters: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Search a single specialized engine."""
        engine = self.engines.get(engine_id)
        if not engine:
            return {"success": False, "error": f"Unknown engine: {engine_id}"}

        start_time = time.time()
        max_p = max_pages or engine.max_pages
        all_results = []

        await rate_limit_manager.wait_for(f"search_{engine_id}")

        # Build query with filters
        full_query = query
        if filters:
            filter_parts = []
            for key, value in filters.items():
                if key in engine.supports_filters:
                    filter_parts.append(f"{key}:{value}")
            if filter_parts:
                full_query += " " + " ".join(filter_parts)

        async with browser_manager.get_page(session_id) as page:
            try:
                for page_num in range(1, max_p + 1):
                    # Build search URL
                    if page_num == 1:
                        search_url = f"{engine.base_url}{engine.search_path}?{engine.query_param}={quote_plus(full_query)}"
                    else:
                        search_url = None  # Will click pagination

                    if page_num == 1:
                        await page.goto(search_url, wait_until="networkidle", timeout=settings.browser_timeout_ms)
                    else:
                        if engine.pagination_selector:
                            clicked = await self._click_pagination(page, engine)
                            if not clicked:
                                break
                            await asyncio.sleep(2)
                        else:
                            break

                    # Wait for results
                    await page.wait_for_selector(engine.wait_for_selector, timeout=settings.extract_timeout_ms)

                    # Extract results
                    page_results = await self._extract_results(page, engine, max_results_per_page)
                    if not page_results:
                        break
                    all_results.extend(page_results)

            except Exception as e:
                logger.error(f"Search failed for {engine_id}: {e}")
                return {"success": False, "error": str(e), "results": all_results}

        took_ms = int((time.time() - start_time) * 1000)
        return {
            "success": True,
            "engine_id": engine_id,
            "engine_name": engine.name,
            "category": engine.category,
            "query": query,
            "filters": filters,
            "results": all_results,
            "total_found": len(all_results),
            "took_ms": took_ms,
        }

    async def _extract_results(self, page: Page, engine: SpecializedEngine, max_results: int) -> List[Dict[str, Any]]:
        """Extract results from page."""
        selectors = engine.result_selectors
        container = engine.result_container_selector

        results = await page.evaluate(f"""
            () => {{
                const containers = document.querySelectorAll('{container}');
                const results = [];
                const max = {max_results};
                
                for (let i = 0; i < Math.min(containers.length, max); i++) {{
                    const c = containers[i];
                    
                    let title = '';
                    const titleEl = c.querySelector('{selectors.get("title", "")}');
                    if (titleEl) title = titleEl.innerText.trim();
                    
                    let url = '';
                    const urlEl = c.querySelector('{selectors.get("url", "")}');
                    if (urlEl) url = urlEl.href || urlEl.getAttribute('href') || '';
                    
                    let snippet = '';
                    const snippetEl = c.querySelector('{selectors.get("snippet", "")}');
                    if (snippetEl) snippet = snippetEl.innerText.trim();
                    
                    let metadata = '';
                    const metaEl = c.querySelector('{selectors.get("metadata", "")}');
                    if (metaEl) metadata = metaEl.innerText.trim();
                    
                    // Additional fields
                    const extra = {{}};
                    for (const [key, selector] of Object.entries({json.dumps(selectors)})) {{
                        if (!['title', 'url', 'snippet', 'metadata', 'container'].includes(key)) {{
                            const el = c.querySelector(selector);
                            if (el) extra[key] = el.innerText.trim();
                        }}
                    }}
                    
                    if (title && url) {{
                        results.push({{title, url, snippet, metadata, ...extra}});
                    }}
                }}
                return results;
            }}
        """)

        return results

    async def _click_pagination(self, page: Page, engine: SpecializedEngine) -> bool:
        if not engine.pagination_selector:
            return False
        try:
            selectors = engine.pagination_selector.split(", ")
            for selector in selectors:
                try:
                    await page.wait_for_selector(selector.strip(), timeout=5000)
                    await page.click(selector.strip(), timeout=5000)
                    await page.wait_for_load_state("networkidle", timeout=15000)
                    return True
                except Exception:
                    continue
            return False
        except Exception:
            return False


# Category-based search templates
CATEGORY_TEMPLATES = {
    "code_search": {
        "name": "Code Search",
        "description": "Search across code repositories",
        "engines": ["github_code", "gitlab", "sourcegraph", "grepapp", "searchcode"],
        "default_filters": {},
    },
    "repo_discovery": {
        "name": "Repository Discovery",
        "description": "Find repositories by topic, language, stars",
        "engines": ["github", "gitlab", "bitbucket"],
        "default_filters": {"stars": ">100"},
    },
    "package_search": {
        "name": "Package Search",
        "description": "Search package registries",
        "engines": ["npm", "pypi", "cargo", "maven", "nuget"],
        "default_filters": {},
    },
    "docs_search": {
        "name": "Documentation Search",
        "description": "Find documentation and guides",
        "engines": ["readthedocs", "gitbook", "devdocs"],
        "default_filters": {},
    },
    "article_search": {
        "name": "Technical Articles",
        "description": "Developer articles and tutorials",
        "engines": ["devto", "hashnode", "freecodecamp", "medium"],
        "default_filters": {},
    },
    "community_qa": {
        "name": "Community Q&A",
        "description": "Stack Overflow, Reddit, Stack Exchange",
        "engines": ["stackoverflow", "stackexchange", "reddit_programming"],
        "default_filters": {},
    },
    "academic_search": {
        "name": "Academic Papers",
        "description": "Research papers and citations",
        "engines": ["google_scholar", "semantic_scholar", "arxiv", "pubmed"],
        "default_filters": {"year": "2023-2025"},
    },
    "api_search": {
        "name": "API Discovery",
        "description": "Find APIs and endpoints",
        "engines": ["rapidapi", "publicapis", "postman"],
        "default_filters": {},
    },
    "security_audit": {
        "name": "Security & Vulnerabilities",
        "description": "CVEs, advisories, security issues",
        "engines": ["cve", "github_advisory"],
        "default_filters": {"severity": "high"},
    },
    "container_search": {
        "name": "Container Images",
        "description": "Docker/container images",
        "engines": ["dockerhub", "quay"],
        "default_filters": {"official": "true"},
    },
    "learning_paths": {
        "name": "Learning Resources",
        "description": "Roadmaps, guides, curated lists",
        "engines": ["roadmap_sh", "awesome_lists", "devdocs"],
        "default_filters": {},
    },
    "comprehensive_tech": {
        "name": "Comprehensive Tech Search",
        "description": "All technical sources combined",
        "engines": ["github", "npm", "pypi", "stackoverflow", "devto", "arxiv", "dockerhub", "readthedocs"],
        "default_filters": {},
    },
}


class SpecializedSearchOrchestrator:
    """Orchestrates specialized searches across categories."""

    def __init__(self):
        self.automator = SpecializedSearchAutomator()

    async def search_category(
        self,
        category: str,
        query: str,
        max_pages: int = 2,
        max_results_per_page: int = 10,
        max_concurrent: int = 5,
        session_id: Optional[str] = None,
        custom_filters: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """Search all engines in a category."""
        template = CATEGORY_TEMPLATES.get(category)
        if not template:
            return {"error": f"Unknown category: {category}"}

        engines = template["engines"]
        filters = {**template["default_filters"], **(custom_filters or {})}

        semaphore = asyncio.Semaphore(max_concurrent)
        start_time = time.time()

        async def search_one(engine_id: str) -> Dict[str, Any]:
            async with semaphore:
                return await self.automator.search_engine(
                    engine_id, query, max_pages, max_results_per_page, session_id, filters
                )

        tasks = [search_one(e) for e in engines]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        # Process results
        successful = 0
        failed = 0
        results_by_engine = {}
        all_results = []
        errors = []

        for i, result in enumerate(results):
            engine = engines[i]
            if isinstance(result, Exception):
                failed += 1
                errors.append(f"{engine}: {str(result)}")
                results_by_engine[engine] = []
            elif result.get("success"):
                successful += 1
                results_by_engine[engine] = result["results"]
                all_results.extend(result["results"])
            else:
                failed += 1
                errors.append(f"{engine}: {result.get('error', 'Unknown error')}")
                results_by_engine[engine] = []

        # Aggregate
        aggregated = self._aggregate_results(all_results)

        took_ms = int((time.time() - start_time) * 1000)

        return {
            "category": category,
            "template": template["name"],
            "query": query,
            "filters": filters,
            "engines_used": engines,
            "successful_engines": successful,
            "failed_engines": failed,
            "total_raw_results": len(all_results),
            "unique_results": len(aggregated),
            "results_by_engine": results_by_engine,
            "aggregated_results": aggregated,
            "took_ms": took_ms,
            "errors": errors,
        }

    async def search_multiple_categories(
        self,
        categories: List[str],
        query: str,
        max_pages: int = 1,
        max_results_per_page: int = 5,
        max_concurrent: int = 5,
        session_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Search across multiple categories."""
        results = {}
        for cat in categories:
            results[cat] = await self.search_category(cat, query, max_pages, max_results_per_page, max_concurrent, session_id)
        return {
            "query": query,
            "categories": categories,
            "results": results,
        }

    def _aggregate_results(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen = set()
        unique = []
        for r in results:
            url = r.get("url", "")
            if url and url not in seen:
                seen.add(url)
                unique.append(r)
        return unique


# Global instances
specialized_automator = SpecializedSearchAutomator()
specialized_orchestrator = SpecializedSearchOrchestrator()


async def quick_specialized_search(
    category: str,
    query: str,
    max_pages: int = 2,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Quick search using a category template."""
    return await specialized_orchestrator.search_category(
        category, query, max_pages, max_results_per_page=10, session_id=session_id
    )


async def deep_dive_research(
    topic: str,
    categories: Optional[List[str]] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Deep dive research across multiple categories."""
    if categories is None:
        categories = [
            "code_search", "repo_discovery", "package_search", "docs_search",
            "article_search", "academic_search", "api_search", "security_audit"
        ]
    return await specialized_orchestrator.search_multiple_categories(categories, topic, max_pages=2, session_id=session_id)
