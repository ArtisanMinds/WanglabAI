"""One explicit WeChat article fetch: strict URLs, one page, no off-domain redirects."""
import asyncio

import httpx
import pytest

from open_webui.utils.library import wechat

TOKEN_URL = "https://mp.weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA"
ARTICLE = """<!DOCTYPE html><html><head>
<meta property="og:title" content="OG title">
<script>
var attrs = { nickname: "data-miniprogram-nickname" };
var nickname = htmlDecode("机器之心&amp;Lab");
var user_name = "gh_0123456789ab";
var author = "张三";
var ct = "1793117893";
var msg_title = 'Nature Machine Intelligence: \\'world models\\' &amp; agents'.html(false);
var msg_desc = htmlDecode("一篇论文解读 &lt;NMI&gt;");
var msg_cdn_url = "https://mmbiz.qpic.cn/cover/0?wx_fmt=jpeg";
var content_noencode = "\\x3cspan\\x3edoi.org/10.1038/s42256-026-01252-6\\x3c/span\\x3e";
</script></head><body>
<h1 id="activity-name">Fallback title</h1>
<div id="js_content" style="visibility: hidden;">
  <section><h2>研究背景</h2><p>第一段&nbsp;文字，  见论文。</p></section>
  <p><img data-src="https://mmbiz.qpic.cn/img/1.png"></p>
  <section><span>原文链接：https://www.nature.com/articles/s42256-026-01252-6。</span></section>
  <p>另见 DOI: 10.1101/2025.01.02.123456.</p>
  <ul><li>要点一</li><li>要点二</li></ul>
  <p><a href="https://arxiv.org/abs/2501.00001">arXiv</a>
     <a href="https://mp.weixin.qq.com/mp/profile_ext?action=home">往期文章</a>
     <a href="https://arxiv.org/abs/2501.00001">again</a></p>
</div></body></html>"""
DELETED = '<html><body><div class="weui-msg"><p>该内容已被发布者删除</p></div></body></html>'
VERIFY = "<html><body><p>环境异常</p><p>当前环境异常，完成验证后即可继续访问。</p></body></html>"


def fetch(handler, url=TOKEN_URL):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await wechat.fetch_article(url, client=client)
    return asyncio.run(run())


@pytest.mark.parametrize("url,expected", [
    (TOKEN_URL + "?scene=1&from=timeline#rd", TOKEN_URL),
    ("http://mp.weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA/", TOKEN_URL),
    ("https://mp.weixin.qq.com/s?__biz=MzA3&mid=2650&idx=1&sn=abc&chksm=x&scene=21#wechat_redirect",
     "https://mp.weixin.qq.com/s?__biz=MzA3&mid=2650&idx=1&sn=abc"),
])
def test_validate_url_keeps_only_article_identity(url, expected):
    assert wechat.validate_url(url) == expected


@pytest.mark.parametrize("url", [
    "https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz=MzA3",
    "https://mp.weixin.qq.com/mp/appmsgalbum?__biz=MzA3&album_id=1",
    "https://mp.weixin.qq.com/s?__biz=MzA3&mid=2650&idx=1",
    "https://mp.weixin.qq.com.evil.com/s/VWjcSGmLaXtaAK-oC4wJSA",
    "https://weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA",
    "ftp://mp.weixin.qq.com/s/VWjcSGmLaXtaAK-oC4wJSA",
    "https://mp.weixin.qq.com/s/bad token",
    "",
])
def test_validate_url_rejects_everything_else(url):
    with pytest.raises(ValueError, match="unsupported_article_url"):
        wechat.validate_url(url)


def test_fetch_parses_metadata_text_dois_and_links():
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html; charset=utf-8"})

    article = fetch(handler, TOKEN_URL + "?scene=1")
    assert [str(r.url) for r in requests] == [TOKEN_URL]
    assert "Chrome" in requests[0].headers["user-agent"]
    assert article["url"] == TOKEN_URL
    assert article["title"] == "Nature Machine Intelligence: 'world models' & agents"
    assert article["account"] == "机器之心&Lab"
    assert article["account_id"] == "gh_0123456789ab"
    assert article["author"] == "张三"
    assert article["published_at"] == 1793117893
    assert article["summary"] == "一篇论文解读 <NMI>"
    assert article["cover_url"] == "https://mmbiz.qpic.cn/cover/0?wx_fmt=jpeg"
    text = article["text"]
    assert "## 研究背景\n\n第一段 文字， 见论文。\n\n[图片]" in text
    assert "- 要点一\n\n- 要点二" in text
    assert "visibility" not in text and "mmbiz" not in text
    assert article["dois"] == ["10.1101/2025.01.02.123456", "10.1038/s42256-026-01252-6"]
    assert article["links"] == ["https://arxiv.org/abs/2501.00001",
                                "https://www.nature.com/articles/s42256-026-01252-6"]
    assert isinstance(article["fetched_at"], int)


@pytest.mark.parametrize("page,code", [(DELETED, "article_unavailable"), (VERIFY, "article_verification_required")])
def test_unavailable_pages_have_clear_codes(page, code):
    with pytest.raises(ValueError, match=code):
        fetch(lambda request: httpx.Response(200, text=page))


def test_http_error_status_is_unavailable():
    with pytest.raises(ValueError, match="article_unavailable"):
        fetch(lambda request: httpx.Response(404))


def test_redirect_within_wechat_is_followed_but_bounded():
    hops = []

    def handler(request):
        hops.append(request.url.path)
        if request.url.path == "/mp/wappoc_appmsgcaptcha":
            return httpx.Response(200, text=VERIFY)
        return httpx.Response(302, headers={"location": "/mp/wappoc_appmsgcaptcha?target=x"})

    with pytest.raises(ValueError, match="article_verification_required"):
        fetch(handler)
    assert hops == ["/s/VWjcSGmLaXtaAK-oC4wJSA", "/mp/wappoc_appmsgcaptcha"]

    hops.clear()
    with pytest.raises(ValueError, match="article_redirect_rejected"):
        fetch(lambda request: hops.append(1) or httpx.Response(302, headers={"location": TOKEN_URL}))
    assert len(hops) == wechat.MAX_REDIRECTS + 1


def test_off_domain_redirect_is_rejected_without_request():
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(302, headers={"location": "https://evil.example/s/abc"})

    with pytest.raises(ValueError, match="article_redirect_rejected"):
        fetch(handler)
    assert hosts == ["mp.weixin.qq.com"]


def test_size_limit_applies_to_streamed_body(monkeypatch):
    monkeypatch.setattr(wechat, "MAX_BYTES", 1024)

    async def stream():
        for _ in range(4):
            yield b"x" * 512

    with pytest.raises(ValueError, match="article_too_large"):
        fetch(lambda request: httpx.Response(200, content=stream()))
    with pytest.raises(ValueError, match="article_too_large"):
        fetch(lambda request: httpx.Response(200, headers={"content-length": "2048"}, content=b""))


def test_network_errors_map_to_fetch_failed():
    def handler(request):
        raise httpx.ConnectTimeout("slow", request=request)

    with pytest.raises(ValueError, match="article_fetch_failed"):
        fetch(handler)


def test_rate_limiter_allows_one_fetch_per_user_per_interval(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(wechat.time, "monotonic", lambda: now[0])
    limiter = wechat.RateLimiter(interval=30)
    assert limiter.acquire("u1") == 0.0
    assert limiter.acquire("u1") == 30.0
    assert limiter.acquire("u2") == 0.0
    now[0] += 30
    assert limiter.acquire("u1") == 0.0


def test_article_markdown_keeps_pictures_in_place_with_their_wechat_urls():
    async def handler(request):
        return httpx.Response(200, text=ARTICLE)
    article = fetch(handler)
    assert article["images"] == ["https://mmbiz.qpic.cn/img/1.png"]
    assert "![图片](wechat-image:0)" in article["markdown"] and "## 研究背景" in article["markdown"]
    assert article["markdown"].index("第一段") < article["markdown"].index("wechat-image:0") < article["markdown"].index("原文链接")
    assert "[图片]" in article["text"] and "wechat-image" not in article["text"]


PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 32


def images(handler, urls):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await wechat.fetch_images(urls, client=client)
    return asyncio.run(run())


def test_pictures_come_only_from_wechat_hosts_as_bounded_raster_images(monkeypatch):
    requested = []

    def handler(request):
        requested.append(str(request.url))
        assert request.headers["referer"] == "https://mp.weixin.qq.com/"
        if "big" in request.url.path:
            return httpx.Response(200, content=PNG + b"y" * 200)
        if "svg" in request.url.path:
            return httpx.Response(200, content=b"<svg xmlns='http://www.w3.org/2000/svg'/>")
        if "moved" in request.url.path:
            return httpx.Response(302, headers={"location": "https://evil.example/x.png"})
        return httpx.Response(200, content=PNG)
    monkeypatch.setattr(wechat, "MAX_IMAGE_BYTES", 100)
    found = images(handler, ["https://mmbiz.qpic.cn/a.png", "https://evil.example/b.png", "https://mmbiz.qpic.cn/big.png",
                             "https://mmbiz.qpic.cn/svg", "https://mmbiz.qpic.cn/moved", "javascript:alert(1)"])
    assert list(found) == [0] and found[0]["type"] == "png" and found[0]["data"] == PNG
    assert not any("evil" in url for url in requested)
    monkeypatch.setattr(wechat, "MAX_IMAGES", 2)
    monkeypatch.setattr(wechat, "MAX_IMAGES_BYTES", len(PNG) + 10)
    found = images(lambda request: httpx.Response(200, content=PNG), [f"https://mmbiz.qpic.cn/{n}.png" for n in range(5)])
    assert list(found) == [0]  # the second picture would pass the total size limit; the rest exceed the count


def test_identical_pictures_are_stored_once(tmp_path, monkeypatch):
    import hashlib
    from open_webui.utils.library import articles, storage

    monkeypatch.setattr(storage, "DATA_DIR", tmp_path)
    digest = hashlib.sha256(PNG).hexdigest()
    first = articles.save_image(digest, "png", PNG)
    assert articles.save_image(digest, "png", PNG) == first == f"{digest}.png"
    assert [path.name for path in (tmp_path / "library" / "images").rglob("*") if path.is_file()] == [first]
    with pytest.raises(ValueError):
        articles.image_path("../../etc/passwd")


def test_cleanup_drops_only_the_numbered_paragraphs_the_model_names():
    from open_webui.utils.library import articles

    text = "背景介绍。\n\n![图片](/api/v1/library/papers/p/links/l/images/a.png)\n\n扫码关注我们\n\n![图片](/x/qr.png)"
    prompt = articles.numbered(text)
    assert prompt.startswith("[0] 背景介绍。") and "[1] ![图片](img:0)" in prompt and "[3] ![图片](img:1)" in prompt
    kept, removed = articles.remove_paragraphs(text, [2, 3, True, "1", 99])
    assert removed == 2 and kept == "背景介绍。\n\n![图片](/api/v1/library/papers/p/links/l/images/a.png)"
    assert articles.remove_paragraphs(text, None) == (text, 0)
    assert "remove" in articles.cleanup_prompt() and "When unsure, keep it" in articles.cleanup_prompt()
    assert articles.passages(kept) == ["背景介绍。"]


def test_article_markdown_preserves_links_tables_code_and_captions():
    page = '''<div id="js_content"><h2>Study</h2><p>A <strong>key result</strong> in
    <a href="https://doi.org/10.1038/example">the paper</a>.</p>
    <figure><img data-src="https://mmbiz.qpic.cn/figure.png" alt="Figure 1"/>
    <figcaption>Figure 1. The observed trajectory.</figcaption></figure>
    <ol><li>Extract</li><li>Compare</li></ol>
    <table><tr><th>Model</th><th>Score</th></tr><tr><td>A</td><td>0.9</td></tr></table>
    <pre>def score(x):\n\n    return x + 1</pre>
    <blockquote><p>Original quotation.</p></blockquote>
    <p><a href="javascript:alert(1)">unsafe link label</a></p></div>'''
    article = wechat.parse_article(page, TOKEN_URL)
    markdown = article["markdown"]
    assert '**key result**' in markdown
    assert '[the paper](https://doi.org/10.1038/example)' in markdown
    assert markdown.index('wechat-image:0') < markdown.index('Figure 1. The observed')
    assert '![Figure 1](wechat-image:0)' in markdown
    assert '1. Extract' in markdown and '2. Compare' in markdown
    assert '| Model | Score |\n| --- | --- |\n| A | 0.9 |' in markdown
    assert '```\ndef score(x):\n\n    return x + 1\n```' in markdown
    assert '> Original quotation.' in markdown
    assert 'unsafe link label' in markdown and 'javascript:' not in markdown


def test_cleanup_keeps_code_dois_captions_and_unidentified_images():
    from open_webui.utils.library import articles

    content = ('Intro\n\n```python\nx = 1\n\ny = 2\n```\n\n'
               '| Method | Result |\n| --- | --- |\n| A | 9 |\n\n'
               'Figure 1. Research result\n\nhttps://doi.org/10.1038/example\n\n'
               '![Figure](/x/figure.png)\n\n扫码关注我们\n\n![QR](/x/qr.png)')
    parts = articles.paragraphs(content)
    assert len(parts) == 8 and 'x = 1\n\ny = 2' in parts[1]
    cleaned, count = articles.remove_paragraphs(content, [1, 2, 3, 4, 5, 6, 7])
    assert count == 2
    assert 'x = 1\n\ny = 2' in cleaned and 'doi.org' in cleaned and 'Figure 1.' in cleaned
    assert '/x/figure.png' in cleaned and '扫码' not in cleaned and '/x/qr.png' not in cleaned


def test_cleanup_never_drops_unseen_paragraphs_or_returns_empty_article(monkeypatch):
    from open_webui.utils.library import articles

    monkeypatch.setattr(articles, 'MAX_PROMPT_PARAGRAPHS', 1)
    assert articles.remove_paragraphs('First\n\nSecond', [1]) == ('First\n\nSecond', 0)
    assert articles.remove_paragraphs('First', [0]) == ('First', 0)
