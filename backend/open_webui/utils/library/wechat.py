"""Fetch one public WeChat official-account article on an explicit user request.

Exactly one page is requested per call: account history, albums and "more
articles" links are never followed. The public article page is read directly
from mp.weixin.qq.com; no third-party mirror is used. The pictures of that one
article are downloaded from WeChat's own image hosts so it can be read locally.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import html
import re
import time
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup, NavigableString

HOST = "mp.weixin.qq.com"
TIMEOUT = 15.0
MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 3
MAX_TEXT = 200_000
MAX_LINKS = 50
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
}
ARTICLE_PARAMS = ("__biz", "mid", "idx", "sn")
VERIFICATION_MARKERS = ("环境异常", "完成验证后即可继续访问", "wappoc_appmsgcaptcha", "secitptpage/verify", "captcha")
WECHAT_HOSTS = ("weixin.qq.com", "qpic.cn", "qlogo.cn")
BLOCK_TAGS = {"p", "div", "section", "blockquote", "figure", "figcaption", "pre", "table", "tr",
              "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6"}
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")
URL_RE = re.compile(r"https?://[!#-;=?-~]+")  # printable ASCII except space, quotes, < and >
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{6,}")
IMAGE_HOSTS = ("qpic.cn", "qlogo.cn")
MAX_IMAGES = 60
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES_BYTES = 60 * 1024 * 1024
IMAGE_CONCURRENCY = 6
IMAGE_REF = "wechat-image:"  # placeholder in parse_article()["markdown"], followed by an index into ["images"]
# Raster formats only, recognised from the bytes; SVG is never stored.
IMAGE_SIGNATURES = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"), (b"GIF87a", "gif"), (b"GIF89a", "gif"))


def validate_url(url: str) -> str:
    """Return the canonical article URL, keeping only parameters that identify it."""
    parts = urlsplit((url or "").strip())
    if parts.scheme not in ("https", "http") or parts.hostname != HOST or parts.port not in (None, 443):
        raise ValueError("unsupported_article_url")
    path = parts.path.rstrip("/")
    if path.startswith("/s/") and TOKEN_RE.fullmatch(path[3:]):
        return f"https://{HOST}{path}"
    if path == "/s":
        query = parse_qs(parts.query)
        values = {key: (query.get(key) or [""])[0].strip() for key in ARTICLE_PARAMS}
        if all(values.values()):
            return f"https://{HOST}/s?{urlencode(values)}"
    raise ValueError("unsupported_article_url")


async def fetch_article(url: str, *, client: httpx.AsyncClient | None = None) -> dict:
    """GET one article page and return its metadata, readable text, DOIs and outbound links."""
    canonical = validate_url(url)
    owned = client is None
    client = client or httpx.AsyncClient()
    try:
        page = await _get(client, canonical)
    finally:
        if owned:
            await client.aclose()
    return parse_article(page, canonical)


async def _get(client: httpx.AsyncClient, url: str) -> str:
    for _ in range(MAX_REDIRECTS + 1):
        try:
            async with client.stream("GET", url, headers=HEADERS, timeout=TIMEOUT,
                                     follow_redirects=False) as response:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    target = urlsplit(url)
                    if target.scheme != "https" or target.hostname != HOST:
                        raise ValueError("article_redirect_rejected")
                    continue
                if response.status_code != 200:
                    raise ValueError("article_unavailable")
                if int(response.headers.get("content-length") or 0) > MAX_BYTES:
                    raise ValueError("article_too_large")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise ValueError("article_too_large")
                return body.decode(response.encoding or "utf-8", "replace")
        except httpx.HTTPError as error:
            raise ValueError("article_fetch_failed") from error
    raise ValueError("article_redirect_rejected")


def parse_article(page: str, url: str) -> dict:
    soup = BeautifulSoup(page, "html.parser")
    content = soup.find(id="js_content")
    if content is None or not content.get_text(strip=True) and not content.find("img"):
        if any(marker in page for marker in VERIFICATION_MARKERS):
            raise ValueError("article_verification_required")
        raise ValueError("article_unavailable")

    hrefs = [unquote(a["href"]) for a in content.find_all("a", href=True)]
    images: list[str] = []
    markdown = _readable_text(copy.copy(content), images)[:MAX_TEXT]
    text = _readable_text(content)[:MAX_TEXT]
    published = _js_var(page, "ct") or _js_var(page, "create_time")
    return {
        "url": url,
        "title": _js_var(page, "msg_title") or _meta(soup, "og:title") or _node_text(soup, "activity-name"),
        "account": _js_var(page, "nickname") or _node_text(soup, "js_name"),
        "account_id": _js_var(page, "user_name"),
        "author": _js_var(page, "author") or _meta(soup, "author"),
        "published_at": int(published) if published.isdigit() else None,
        "summary": _js_var(page, "msg_desc") or _meta(soup, "og:description"),
        "cover_url": _js_var(page, "msg_cdn_url") or _meta(soup, "og:image"),
        "text": text,
        # The same body as Markdown; each picture is ![图片](wechat-image:N) with N an index into "images".
        "markdown": markdown,
        "images": images,
        # Escaped JS strings may carry DOIs that the rendered body does not.
        "dois": _dois([text, *hrefs, html.unescape(_js_unescape(page))]),
        "links": _links([*hrefs, *URL_RE.findall(text)]),
        "fetched_at": int(time.time()),
    }


def _js_unescape(value: str) -> str:
    def replace(match: re.Match) -> str:
        code = match.group(1) or match.group(2)
        if code:
            return chr(int(code, 16))
        char = match.group(3)
        return {"n": "\n", "t": "\t", "r": "\r"}.get(char, char)
    return re.sub(r"\\x([0-9a-fA-F]{2})|\\u([0-9a-fA-F]{4})|\\(.)", replace, value)


def _js_var(page: str, name: str) -> str:
    """Read `var name = "..."`, `htmlDecode("...")` or `'...'.html(false)` from the inline scripts."""
    value = r"\s*(?:htmlDecode\()?\s*(['\"])((?:\\.|(?!\1).)*)\1"
    # The declaration wins: the page also maps keys such as `nickname: "data-…"` elsewhere.
    for pattern in (rf"\bvar\s+{name}\s*={value}", rf"(?<![\w.\-]){name}\s*[=:]{value}"):
        for match in re.finditer(pattern, page):
            if text := html.unescape(_js_unescape(match.group(2))).strip():
                return text
    return ""


def _meta(soup: BeautifulSoup, name: str) -> str:
    tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
    return (tag.get("content") or "").strip() if tag else ""


def _node_text(soup: BeautifulSoup, node_id: str) -> str:
    node = soup.find(id=node_id)
    return node.get_text(" ", strip=True) if node else ""


def image_url(value: str) -> str | None:
    """An article picture on WeChat's image hosts as an https URL, else None."""
    parts = urlsplit(html.unescape((value or "").strip()))
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or parts.port not in (None, 80, 443):
        return None
    if not any(host == name or host.endswith("." + name) for name in IMAGE_HOSTS):
        return None
    return f"https://{host}{parts.path}" + (f"?{parts.query}" if parts.query else "")


def image_type(data: bytes) -> str | None:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return next((kind for signature, kind in IMAGE_SIGNATURES if data.startswith(signature)), None)


async def fetch_images(urls: list[str], *, client: httpx.AsyncClient | None = None) -> dict[int, dict]:
    """Download the article's pictures: index → {"sha256", "type", "data"}.

    Bounded by count, size per picture and total size; a picture that fails, is too
    large, redirects or is not a raster image is left out.
    """
    wanted = [(index, image_url(url)) for index, url in enumerate(urls[:MAX_IMAGES])]
    owned = client is None
    client = client or httpx.AsyncClient()
    slots = asyncio.Semaphore(IMAGE_CONCURRENCY)

    async def one(url: str) -> bytes | None:
        async with slots:
            try:
                async with client.stream("GET", url, timeout=TIMEOUT, follow_redirects=False, headers={
                        **HEADERS, "Accept": "image/*", "Referer": f"https://{HOST}/"}) as response:
                    if response.status_code != 200 or int(response.headers.get("content-length") or 0) > MAX_IMAGE_BYTES:
                        return None
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body += chunk
                        if len(body) > MAX_IMAGE_BYTES:
                            return None
                    return bytes(body)
            except httpx.HTTPError:
                return None

    try:
        bodies = await asyncio.gather(*(one(url) if url else asyncio.sleep(0) for _, url in wanted))
    finally:
        if owned:
            await client.aclose()
    found, total = {}, 0
    for (index, _), data in zip(wanted, bodies):
        kind = image_type(data) if data else None
        if not kind or total + len(data) > MAX_IMAGES_BYTES:
            continue
        total += len(data)
        found[index] = {"sha256": hashlib.sha256(data).hexdigest(), "type": kind, "data": data}
    return found


def _readable_text(content, images: list[str] | None = None) -> str:
    """Readable body text. With `images`, pictures become Markdown image placeholders and
    their source URLs are appended to that list; without it they become [图片]."""
    for tag in content.find_all(["script", "style"]):
        tag.decompose()
    protected = {}

    def preserve(tag, text):
        key = f"LIBRARYBLOCK{len(protected)}END"
        protected[key] = text
        tag.replace_with(NavigableString(f"\n{key}\n"))

    if images is not None:
        # Keep source code whitespace and table rows intact through the plain-text
        # normalizer below. The existing Markdown renderer handles both formats.
        for tag in content.find_all("pre"):
            code = tag.get_text().strip("\n")
            fence = "`" * max(3, max((len(item) for item in re.findall(r"`+", code)), default=0) + 1)
            preserve(tag, f"{fence}\n{code}\n{fence}")
    for img in content.find_all("img"):
        source = image_url(img.get("data-src") or img.get("src") or "") if images is not None else None
        if images is None:
            img.replace_with(NavigableString("\n[图片]\n"))
        elif source is None or (source not in images and len(images) >= MAX_IMAGES):
            img.decompose()
        else:
            if source not in images:
                images.append(source)
            caption = re.sub(r"[\[\]\n\r]", " ", img.get("alt") or img.get("title") or "图片").strip()[:300]
            img.replace_with(NavigableString(f"\n![{caption}]({IMAGE_REF}{images.index(source)})\n"))
    if images is not None:
        for tag in content.find_all("a", href=True):
            target = urljoin(f"https://{HOST}/", str(tag["href"]).strip())
            parts = urlsplit(target)
            if parts.scheme in {"https", "http"} and parts.hostname and not parts.username:
                label = tag.get_text().strip().replace("[", r"\[").replace("]", r"\]")
                if label and IMAGE_REF not in label:
                    target = target.replace("(", "%28").replace(")", "%29").replace(" ", "%20")
                    tag.replace_with(NavigableString(f"[{label}]({target})"))
        for tag in content.find_all(["strong", "b", "em", "i", "code"]):
            marker = "**" if tag.name in {"strong", "b"} else "`" if tag.name == "code" else "*"
            tag.insert(0, NavigableString(marker)); tag.append(NavigableString(marker))
        for table in content.find_all("table"):
            rows = [[cell.get_text(" ", strip=True).replace("|", r"\|")
                     for cell in row.find_all(["th", "td"], recursive=False)] for row in table.find_all("tr")]
            rows = [row for row in rows if row]
            if not rows:
                continue
            width = max(map(len, rows))
            rows = [row + [""] * (width - len(row)) for row in rows]
            if not table.find("th"):
                rows.insert(0, [""] * width)
            formatted = ["| " + " | ".join(row) + " |" for row in rows]
            formatted.insert(1, "| " + " | ".join(["---"] * width) + " |")
            preserve(table, "\n".join(formatted))
        for tag in content.find_all("blockquote"):
            preserve(tag, "\n".join(f"> {line}" for line in tag.get_text("\n", strip=True).splitlines()))
    for br in content.find_all("br"):
        br.replace_with(NavigableString("\n"))
    for tag in content.find_all(True):
        if tag.name in BLOCK_TAGS:
            prefix = "#" * int(tag.name[1]) + " " if tag.name in ("h1", "h2", "h3", "h4", "h5", "h6") else ""
            if tag.name == "li":
                prefix = (f"{len(tag.find_previous_siblings('li')) + 1}. "
                          if images is not None and tag.parent.name == "ol" else "- ")
            if images is not None and tag.name == "blockquote":
                prefix = "> "
            tag.insert(0, NavigableString(f"\n{prefix}"))
            tag.append(NavigableString("\n"))
    lines = (" ".join(line.replace("\xa0", " ").split()) for line in content.get_text().split("\n"))
    result = "\n\n".join(line for line in lines if line and line not in ("-", "#"))
    for key, value in reversed(list(protected.items())):
        result = result.replace(key, value)
    return result


def _dois(sources: list[str]) -> list[str]:
    found: dict[str, str] = {}
    for source in sources:
        for doi in DOI_RE.findall(source):
            doi = doi.rstrip(".,;:")
            while doi.endswith(")") and doi.count(")") > doi.count("("):
                doi = doi[:-1].rstrip(".,;:")
            found.setdefault(doi.lower(), doi)
    return list(found.values())


def _links(candidates: list[str]) -> list[str]:
    links: list[str] = []
    for link in candidates:
        link = link.strip().rstrip(".,;:)")
        host = urlsplit(link).hostname or ""
        if (link.startswith(("http://", "https://")) and host and link not in links
                and not any(host == h or host.endswith("." + h) for h in WECHAT_HOSTS)):
            links.append(link)
    return links[:MAX_LINKS]


class RateLimiter:
    """Allow one fetch per key (usually a user id) per interval.

    State is in memory and per process, so with N Uvicorn workers a user may
    reach at most N fetches per interval in the worst case.
    """

    def __init__(self, interval: float = 30.0):
        self.interval = interval
        self._last: dict[str, float] = {}

    def acquire(self, key: str) -> float:
        """Record and return 0.0 when allowed; otherwise return seconds to wait."""
        now = time.monotonic()
        wait = self._last[key] + self.interval - now if key in self._last else 0.0
        if wait > 0:
            return wait
        if len(self._last) > 10_000:
            self._last = {k: t for k, t in self._last.items() if now - t < self.interval}
        self._last[key] = now
        return 0.0
