import logging
from typing import Optional

import requests
from open_webui.retrieval.web.main import SearchResult, get_filtered_results

log = logging.getLogger(__name__)

TAVILY_API_BASE = "https://api.tavily.com"


def get_tavily_api_base_url(api_base_url: Optional[str] = None) -> str:
    api_base = (api_base_url or TAVILY_API_BASE).rstrip("/")
    if api_base.endswith("/search"):
        return api_base[: -len("/search")]
    if api_base.endswith("/extract"):
        return api_base[: -len("/extract")]
    return api_base


def search_tavily(
    api_key: str,
    query: str,
    count: int,
    filter_list: Optional[list[str]] = None,
    api_base_url: Optional[str] = None,
    # **kwargs,
) -> list[SearchResult]:
    """Search using Tavily's Search API and return the results as a list of SearchResult objects.

    Args:
        api_key (str): A Tavily Search API key
        query (str): The query to search for
        count (int): The maximum number of results to return
        api_base_url (Optional[str]): Custom Tavily API base URL

    Returns:
        list[SearchResult]: A list of search results
    """
    url = f"{get_tavily_api_base_url(api_base_url)}/search"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    data = {"query": query, "max_results": count}
    response = requests.post(url, headers=headers, json=data)
    response.raise_for_status()

    json_response = response.json()

    results = json_response.get("results", [])
    if filter_list:
        results = get_filtered_results(results, filter_list)

    return [
        SearchResult(
            link=result["url"],
            title=result.get("title", ""),
            snippet=result.get("content"),
        )
        for result in results
    ]
