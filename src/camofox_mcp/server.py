"""CamoFox MCP Server — anti-detect browser for AI agents.

Connects to a running CamoFox instance (REST API) and exposes
browser automation tools via MCP (Model Context Protocol).

No local browser is launched — this is a thin MCP wrapper over
the CamoFox REST API running elsewhere (e.g. Docker on Unraid).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from mcp.server.fastmcp import FastMCP

CAMOFOX_URL = os.environ.get("CAMOFOX_URL", "http://localhost:9377")
CAMOFOX_USER = os.environ.get("CAMOFOX_USER", "default")
CAMOFOX_TIMEOUT = int(os.environ.get("CAMOFOX_TIMEOUT", "30"))

mcp = FastMCP(
    "camofox-mcp",
    instructions="Anti-detect browser automation via CamoFox REST API",
)


# ---------------------------------------------------------------------------
# HTTP client (stdlib only — no requests/httpx dependency)
# ---------------------------------------------------------------------------

def _request(method: str, path: str, body: dict | None = None) -> Any:
    """Make a JSON request to the CamoFox server."""
    url = f"{CAMOFOX_URL}{path}"
    data = json.dumps(body).encode() if body else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=CAMOFOX_TIMEOUT) as resp:
            raw = resp.read()
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                return {"raw": raw.decode(errors="replace")}
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")
        return {"error": f"HTTP {e.code}", "detail": detail}
    except urllib.error.URLError as e:
        return {"error": f"Connection failed: {e.reason}"}


def _tab_path(tab_id: str) -> str:
    """URL-safe tab path segment."""
    return urllib.parse.quote(tab_id, safe="")


# ---------------------------------------------------------------------------
# MCP Tools
# ---------------------------------------------------------------------------

@mcp.tool()
def camofox_health() -> str:
    """Check CamoFox server status."""
    return json.dumps(_request("GET", "/health"), indent=2)


@mcp.tool()
def camofox_navigate(url: str, wait_seconds: int = 3) -> str:
    """Open a URL in a new tab and return the accessibility snapshot.

    Args:
        url: The URL to navigate to.
        wait_seconds: Seconds to wait for page load before taking snapshot.
    """
    session_key = f"mcp-{int(time.time())}"
    result = _request("POST", "/tabs", {
        "userId": CAMOFOX_USER,
        "sessionKey": session_key,
        "url": url,
    })
    if isinstance(result, dict) and "error" in result:
        return json.dumps(result, indent=2)

    tab_id = result.get("tabId", "")
    time.sleep(wait_seconds)

    snap = _request("GET", f"/tabs/{_tab_path(tab_id)}/snapshot?userId={CAMOFOX_USER}")
    snapshot_text = snap.get("snapshot", "(empty)") if isinstance(snap, dict) else str(snap)

    return f"TAB_ID={tab_id}\n\n{snapshot_text}"


@mcp.tool()
def camofox_snapshot(tab_id: str, max_chars: int = 10000) -> str:
    """Get the accessibility snapshot of an open tab.

    Args:
        tab_id: The tab ID returned by camofox_navigate.
        max_chars: Maximum characters to return (default 10000).
    """
    snap = _request("GET", f"/tabs/{_tab_path(tab_id)}/snapshot?userId={CAMOFOX_USER}")
    text = snap.get("snapshot", "(empty)") if isinstance(snap, dict) else str(snap)
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n\n... truncated ({len(text)} total chars)"
    return text


@mcp.tool()
def camofox_click(tab_id: str, ref: str) -> str:
    """Click an element by its ref (e.g. 'e1', 'e5').

    After clicking, waits 2 seconds and returns the new snapshot.

    Args:
        tab_id: The tab ID.
        ref: Element reference from the snapshot (e1, e2, etc.).
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/click", {
        "userId": CAMOFOX_USER,
        "ref": ref,
    })
    time.sleep(2)
    return camofox_snapshot(tab_id)


@mcp.tool()
def camofox_type(tab_id: str, ref: str, text: str, press_enter: bool = False) -> str:
    """Type text into an element.

    Args:
        tab_id: The tab ID.
        ref: Element reference from the snapshot.
        text: Text to type.
        press_enter: Whether to press Enter after typing.
    """
    result = _request("POST", f"/tabs/{_tab_path(tab_id)}/type", {
        "userId": CAMOFOX_USER,
        "ref": ref,
        "text": text,
        "pressEnter": press_enter,
    })
    time.sleep(1)
    snap = camofox_snapshot(tab_id)
    return f"Typed: {text!r} (enter={press_enter})\n\n{snap}"


@mcp.tool()
def camofox_scroll(tab_id: str, direction: str = "down") -> str:
    """Scroll the page.

    Args:
        tab_id: The tab ID.
        direction: Scroll direction — 'up', 'down', 'left', or 'right'.
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/scroll", {
        "userId": CAMOFOX_USER,
        "direction": direction,
    })
    time.sleep(1)
    return camofox_snapshot(tab_id)


@mcp.tool()
def camofox_navigate_tab(tab_id: str, url: str) -> str:
    """Navigate an existing tab to a new URL.

    Args:
        tab_id: The tab ID.
        url: The URL to navigate to.
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/navigate", {
        "userId": CAMOFOX_USER,
        "url": url,
    })
    time.sleep(3)
    return camofox_snapshot(tab_id)


@mcp.tool()
def camofox_search(macro: str, query: str) -> str:
    """Search using a built-in macro (e.g. @google_search).

    Available macros: @google_search, @youtube_search, @amazon_search,
    @reddit_search, @wikipedia_search, @twitter_search, @yelp_search,
    @spotify_search, @netflix_search, @linkedin_search, @instagram_search,
    @tiktok_search, @twitch_search

    Args:
        macro: Search macro name (e.g. '@google_search').
        query: Search query string.
    """
    session_key = f"mcp-search-{int(time.time())}"
    tab = _request("POST", "/tabs", {
        "userId": CAMOFOX_USER,
        "sessionKey": session_key,
        "url": "about:blank",
    })
    if isinstance(tab, dict) and "error" in tab:
        return json.dumps(tab, indent=2)

    tab_id = tab.get("tabId", "")
    _request("POST", f"/tabs/{_tab_path(tab_id)}/navigate", {
        "userId": CAMOFOX_USER,
        "macro": macro,
        "query": query,
    })
    time.sleep(3)
    snap = camofox_snapshot(tab_id)
    return f"TAB_ID={tab_id}\n\n{snap}"


@mcp.tool()
def camofox_links(tab_id: str) -> str:
    """Extract all links from the current page.

    Args:
        tab_id: The tab ID.
    """
    result = _request("GET", f"/tabs/{_tab_path(tab_id)}/links?userId={CAMOFOX_USER}")
    return json.dumps(result, indent=2) if isinstance(result, dict) else str(result)


@mcp.tool()
def camofox_screenshot(tab_id: str) -> str:
    """Take a screenshot of the current page. Returns the file path.

    Args:
        tab_id: The tab ID.
    """
    fname = f"/tmp/camofox-{int(time.time())}.png"
    url = f"{CAMOFOX_URL}/tabs/{_tab_path(tab_id)}/screenshot?userId={CAMOFOX_USER}"
    urllib.request.urlretrieve(url, fname)
    return f"Screenshot saved: {fname}"


@mcp.tool()
def camofox_tabs() -> str:
    """List all open tabs."""
    result = _request("GET", f"/tabs?userId={CAMOFOX_USER}")
    return json.dumps(result, indent=2) if isinstance(result, dict) else str(result)


@mcp.tool()
def camofox_close(tab_id: str) -> str:
    """Close a tab.

    Args:
        tab_id: The tab ID to close.
    """
    result = _request("DELETE", f"/tabs/{_tab_path(tab_id)}?userId={CAMOFOX_USER}")
    return json.dumps(result)


@mcp.tool()
def camofox_close_all() -> str:
    """Close all tabs for the current user."""
    result = _request("DELETE", f"/sessions/{CAMOFOX_USER}")
    return json.dumps(result)


@mcp.tool()
def camofox_back(tab_id: str) -> str:
    """Go back in browser history.

    Args:
        tab_id: The tab ID.
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/back", {"userId": CAMOFOX_USER})
    time.sleep(2)
    return camofox_snapshot(tab_id)


@mcp.tool()
def camofox_forward(tab_id: str) -> str:
    """Go forward in browser history.

    Args:
        tab_id: The tab ID.
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/forward", {"userId": CAMOFOX_USER})
    time.sleep(2)
    return camofox_snapshot(tab_id)


@mcp.tool()
def camofox_press(tab_id: str, key: str) -> str:
    """Press a keyboard key.

    Args:
        tab_id: The tab ID.
        key: Key to press (e.g. 'Enter', 'Escape', 'Tab', 'ArrowDown').
    """
    _request("POST", f"/tabs/{_tab_path(tab_id)}/press", {
        "userId": CAMOFOX_USER,
        "key": key,
    })
    time.sleep(1)
    return camofox_snapshot(tab_id)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
