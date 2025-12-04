import os
import scrapy
from urllib.parse import urljoin, urlparse
from scrapy.crawler import CrawlerProcess
from pathlib import Path
import pdb
 
'''
{
    "index": // len unikatne id + stromova struktura
    [
        {
            "
        },
        {},
        {}
    ],
    "contents":
    {
        "id1": {skutocny obsah, linky na stiahnute subory...}
        "id2": ...
    }
}
'''
 
def find_project_root(start: Path | None = None) -> Path:
    """
    Walk up from start (or this file) until we find a .git directory.
    Fallback: the last directory if nothing is found.
    """
    if start is None:
        start = Path(__file__).resolve().parent
    current = start
    while current != current.parent:
        if (current / ".git").exists():
            return current
        current = current.parent
    return start
 
SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = find_project_root(SCRIPT_DIR)
# DOWNLOAD_DIR = PROJECT_ROOT / "downloads"
# pdb.set_trace()
 
# os.makedirs(DOWNLOAD_DIR, exist_ok=True)
# vybrat allowed_domains mimo class
# spravit v FileSpider class funkciu, ktora z danej url prejde stranku (maly refaktor)
# potom mimo class spravit v main() for loop cez allowed_domains
# mkdir (exist=ok) za kazdu url:
# downloads/
# -- puncovyurad.sk
# -- soj.sk
# ------------------------------------------------------------------------ #
# hlavny problem: za kazdu stranku vyrobit json stromovu strukturu stranky #
# ------------------------------------------------------------------------ #
 
class FileSpider(scrapy.Spider):
    name = "filespider"
    start_urls = ["https://puncovyurad.sk/"]
    allowed_domains = ["puncovyurad.sk"]
 
    FILE_EXTS = ["pdf", "doc", "docx", "xls", "xlsx", "csv"]
    DOWNLOAD_DIR = PROJECT_ROOT / "downloads"
 
    def parse(self, response):
        links = response.css("a::attr(href)").getall()
 
        for link in links:
            full = urljoin(response.url, link)
            parsed = urlparse(full)
            ext = parsed.path.split(".")[-1].lower()
 
            # Súbor na stiahnutie
            if ext in self.FILE_EXTS:
                filename = os.path.basename(parsed.path)
                yield scrapy.Request(
                    full,
                    callback=self.save_file,
                    meta={"filename": filename, "file_url": full},
                )
 
            # Pokračovanie v crawlovaní
            elif self.allowed_domains[0] in parsed.netloc:
                yield scrapy.Request(full, callback=self.parse)
 
    def save_file(self, response):
        os.makedirs(self.DOWNLOAD_DIR, exist_ok=True)
        #os.makedirs(DOWNLOAD_DIR, exist_ok=True)
        filename = response.meta["filename"]
        file_path = os.path.join(self.DOWNLOAD_DIR, filename)
        #file_path = os.path.join(DOWNLOAD_DIR, filename)
        #pdb.set_trace()
 
        with open(file_path, "wb") as f:
            f.write(response.body)
 
        print(f"Downloaded: {file_path}")
 
 
# -------------------------
# Spustenie Scrapy z jedného súboru
# -------------------------
 
process = CrawlerProcess(settings={
    "USER_AGENT": "Mozilla/5.0",
    "ROBOTSTXT_OBEY": True,
    "DOWNLOAD_DELAY": 0.5,
    "FEED_FORMAT": "csv",
    "FEED_URI": "report.csv",
})
 
process.crawl(FileSpider)
process.start()