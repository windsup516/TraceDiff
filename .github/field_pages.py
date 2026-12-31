"""Publish only the built viewer and a pinned, public case study. No local trace scan."""

import hashlib
import sys
from io import BytesIO
from pathlib import Path
from shutil import copyfile
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
SITE = "https://windsup516.github.io/TraceDiff/field/"
REPO = "https://github.com/windsup516/TraceDiff"
KIT = "TraceDiff-0.4.0-field-kit"
DIGEST = "43ac82f09f9ff131b7386a9065ca6a0beee6d220c8d49b2663bdf046a28d5923"
GUIDE = "f18a63144311ab72a7dd28e1e40eb2b34d9402beb1401a6b774df886e0fd419d"


def verified(data, expected):
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Published field kit does not match its pinned digest")
    return data


def build(archive, dest):
    raw = verified(archive.read_bytes(), DIGEST)
    with ZipFile(BytesIO(raw)) as src:
        page = verified(src.read(f"{KIT}/TraceDiff.html"), GUIDE).decode("utf-8")

    # Metadata and a static resource bar only. Keep the embedded code, CSP and licenses intact.
    title = "TraceDiff · 64 条查询排名不变，为什么耗时翻倍？"
    description = "同一批 1,014 份文档，9,957 个缓存键失效。对比执行路径、字段、耗时与源码命中，复现修正前后的差别。"
    head = f"""
<title>{title}</title>
<meta property="og:type" content="website">
<meta property="og:url" content="{SITE}">
<meta property="og:site_name" content="TraceDiff">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:image" content="{SITE}preview.png">
<meta property="og:image:width" content="1280">
<meta property="og:image:height" content="640">
<meta name="twitter:card" content="summary_large_image">
<link rel="canonical" href="{SITE}">
<style>
#case-links{{background:var(--surface);border-bottom:1px solid var(--line);color:var(--secondary)}}
#case-links>div{{display:flex;gap:6px 18px;flex-wrap:wrap;align-items:center;min-height:34px;
  width:min(1400px,93%);margin:auto;font-size:12px;font-weight:520}}
#case-links a{{display:inline-flex;align-items:center;min-height:32px;color:var(--secondary)}}
#case-links a:hover,#case-links a:focus-visible{{color:var(--brand);text-decoration:underline}}
#case-links a:last-child{{color:var(--brand);font-weight:650}}
#case-links small{{margin-right:auto;font-size:11px;letter-spacing:.07em}}
html:lang(en) #case-links .zh,html:lang(zh) #case-links .en{{display:none}}
@media(max-width:630px){{
  #case-links small{{display:none}}
  #case-links>div{{justify-content:space-between;gap:0 7px;font-size:11px}}
  #case-links a{{min-height:36px}}
}}
</style>"""
    links = f"""<nav id="case-links" aria-label="TraceDiff"><div>
<small>TRACEDIFF &nbsp; / &nbsp; FIELD NOTES &nbsp; 01</small>
<a href="{REPO}" target="_blank" rel="noreferrer">GitHub ↗</a>
<a class="zh" href="{REPO}/blob/main/docs/index-regression.md" target="_blank" rel="noreferrer">排查笔记 ↗</a>
<a class="en" href="{REPO}/blob/main/docs/index-regression.md#english" target="_blank" rel="noreferrer">Walkthrough ↗</a>
<a href="{KIT}.zip" download><span class="zh">下载复现包</span><span class="en">Replay kit</span> · 6.7 MiB ↓</a>
</div></nav>"""
    if page.count("<title>") != 1 or page.count("<body>") != 1:
        raise ValueError("Unexpected report markup")
    page = page.split("<title>", 1)[0] + head + page.split("</title>", 1)[1]
    page = page.replace("<body>", "<body>\n" + links, 1)
    case = dest / "field"
    case.mkdir(parents=True, exist_ok=True)
    copyfile(ROOT / "dist/TraceDiff.html", dest / "index.html")
    (case / "index.html").write_text(page, encoding="utf-8")
    (case / f"{KIT}.zip").write_bytes(raw)
    (case / f"{KIT}.zip.sha256").write_text(f"{DIGEST}  {KIT}.zip\n", encoding="ascii")
    copyfile(ROOT / "docs/screenshots/rebuild-share.png", case / "preview.png")
    copyfile(ROOT / "docs/screenshots/index-rebuild-zh.png", case / "trace.png")


if __name__ == "__main__":
    build(Path(sys.argv[1]), ROOT / "dist/pages")
