import os
import json
import csv
import scrapy
import mimetypes        # pre save_csv_report()
from urllib.parse import urljoin, urlparse
from scrapy.crawler import CrawlerProcess
from pathlib import Path
import pdb

# ---------------------------------------------------------
# GLOBAL SETTINGS
# ---------------------------------------------------------

DOMAINS = [
    "puncovyurad.sk"
    # "soj.sk",
    # "uvo.gov.sk",
]

FILE_EXTS = ["pdf", "doc", "docx", "xls", "xlsx", "csv"]

# ---------------------------------------------------------
# ZISTENIE ROOT PRIEČINKA PROJEKTU
# ---------------------------------------------------------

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


# ---------------------------------------------------------
# SCRAPY SPIDER 
# ---------------------------------------------------------

class FileSpider(scrapy.Spider):
    name = "filespider"

    def __init__(self, domain=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.domain = domain
        self.start_urls = [f"https://{domain}"]
        self.allowed_domains = [domain]

        # priečinky
        self.domain_dir = PROJECT_ROOT / "downloads" / domain
        self.files_dir = self.domain_dir / "files"

        os.makedirs(self.files_dir, exist_ok=True)

        # štruktúra JSON stromu
        self.index = []
        self.contents = {}

        # visited set
        self.visited = set()

    # -----------z danej url prejde stranku (maly refaktor)------------------------------------------
    def parse(self, response):
        url = response.url

        if url in self.visited:
            return
        self.visited.add(url)

        page_id = f"page_{len(self.contents) + 1}"

        # extrahovanie odkazov
        links = response.css("a::attr(href)").getall()
        full_links = [urljoin(url, link) for link in links]

        # pridanie obsahu do JSON
        self.contents[page_id] = {
            "url": url,
            "links": [],
            "files": []
        }

        node = {"id": page_id, "url": url, "children": []}

        # spracovanie linkov
        for link in full_links:
            parsed = urlparse(link)
            ext = parsed.path.split(".")[-1].lower()

            # súbor na stiahnutie
            if ext in FILE_EXTS:
                filename = os.path.basename(parsed.path)
                filepath = self.files_dir / filename

                self.contents[page_id]["files"].append(str(filepath))

                yield scrapy.Request(
                    link,
                    callback=self.save_file,
                    meta={"filepath": filepath}
                )
                continue

            # normálna stránka v rovnakej doméne
            if self.domain in parsed.netloc:
                self.contents[page_id]["links"].append(link)
                yield scrapy.Request(link, callback=self.parse)
                # pridaj do stromu
                node["children"].append({"url": link})

        self.index.append(node)

    # -----------------------------------------------------
    def save_file(self, response):
        filepath = response.meta["filepath"]
        with open(filepath, "wb") as f:
            f.write(response.body)
        print(f"Downloaded: {filepath}")


    # -----------------------------------------------------
    def save_csv_report(self):
        '''
        page_id     unikátne ID stránky
        filename	názov súboru 
        file_ext	prípona / formát 
        page_url	URL stránky, kde sa súbor nachádza
        file_path	cesta k uloženému súboru (downloads/<domain>/files/...)
        file_size 	veľkosť súboru v bajtoch
        mime_type 	MIME typ súboru 
        '''
        csv_path = self.domain_dir / "report.csv"

        with open(csv_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.writer(csvfile)
            writer.writerow(["page_id", "filename", "file_ext", "page_url", "file_path", "file_size", "mime_type"])

            for page_id, data in self.contents.items():
                for file_path_str in data["files"]:
                    file_path = Path(file_path_str)
                    filename = file_path.name
                    file_ext = file_path.suffix[1:]
                    size = file_path.stat().st_size if file_path.exists() else ""
                    mime_type = mimetypes.guess_type(filename)[0] or ""
                    writer.writerow([page_id, filename, file_ext, data["url"], file_path_str, size, mime_type])

        print(f"CSV report uložený: {csv_path}")


    # -----------------------------------------------------
    def closed(self, reason):
        """Uloženie JSON + CSV po dokončení scrapovania domény."""
        json_path = self.domain_dir / "site_structure.json"

        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(
                {"index": self.index, "contents": self.contents},
                f,
                indent=2,
                ensure_ascii=False
            )

        print(f"\nJSON uložený: {json_path}\n")

        self.save_csv_report()


# ---------------------------------------
# MAIN
# ---------------------------------------
def main():

    process = CrawlerProcess(settings={
        "USER_AGENT": "Mozilla/5.0",
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 0.5,
    })

    
    for domain in DOMAINS:
        process.crawl(FileSpider, domain=domain)

    process.start()

if __name__ == "__main__":
    main()
