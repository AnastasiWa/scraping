import os
import json
import csv
import scrapy
import mimetypes
from urllib.parse import urljoin, urlparse
from scrapy.crawler import CrawlerProcess
from pathlib import Path

# ---------------------------------------------------------
# GLOBAL SETTINGS
# ---------------------------------------------------------

DOMAINS = [
    #"puncovyurad.sk",
    #"www.hbu.sk",
    "www.soi.sk"
    #"www.transpetrol.sk",
    #"www.javys.sk",
    #"www.spp.sk",
    #"www.seas.sk",
    #"www.zse.sk",
    #"www.sseholding.sk",
    #"www.vseholding.sk",
    #"www.mhmanazment.sk",
    #"www.siea.sk",
    #"www.sario.sk",
    #"muzeumobchodu.sk",
    #"www.mhinvest2.sk",
    #"www.mhinvest.sk",
    #"www.njf.sk",
    #"www.sbagency.sk",
    #"rudnebane.sk",
    #"valaliky.eu"
]

FILE_EXTS = ["pdf", "doc", "docx", "xls", "xlsx", "csv"]

DOWNLOAD_FILES = False

# ---------------------------------------------------------
# PROJECT ROOT
# ---------------------------------------------------------

def find_project_root(start: Path | None = None) -> Path:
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

class LayoutSpider(scrapy.Spider):
    name = "layoutSpider"

    def __init__(self, domain=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.domain = domain
        self.start_urls = [f"https://{domain}"]
        self.allowed_domains = [domain]

        # priečinky
        self.domain_dir = PROJECT_ROOT / "downloads" / domain
        self.files_dir = self.domain_dir / "files"
        os.makedirs(self.files_dir, exist_ok=True)

        # štruktúra JSON grafu
        self.nodes = []
        self.edges = set()
        self.url_to_id = {}

        # kontrolne vypisy
        self.pages_crawled = 0
        self.files_found = 0

    # ------------------------------------------------------
    def parse(self, response):

        # kontrolny vypis 
        self.pages_crawled += 1
        if self.pages_crawled % 100 == 0:
            print(f"\n[CRAWLER] Spracovaných stránok: {self.pages_crawled} | Aktuálna: {response.url}\n")


        current_id = self.get_or_create_node(response.url)
        current_node = self.nodes[current_id]
        current_node["httpStatus"] = response.status 

        links = response.css("a::attr(href)").getall()

        for href in links:
            full_url = urljoin(response.url, href)
            parsed = urlparse(full_url)
            clean_url = parsed._replace(fragment="").geturl()

            target_id = self.get_or_create_node(clean_url)

            self.edges.add((current_id, target_id))
            target_node = self.nodes[target_id]

            # vypis
            if target_node["content"] == "data":
                self.files_found += 1
                print(f"[FILE] Nájdený súbor #{self.files_found}: {clean_url}")

            # stahovanie suborov
            if (
                DOWNLOAD_FILES
                and target_node["content"] == "data"
                and target_node.get("localPath") is None
            ):
                yield scrapy.Request(
                    clean_url,
                    callback=self.save_file,
                    meta={"node_id": target_id},
                    dont_filter=True
                )

            # crawl len interné stránky
            if target_node["content"] == "page" and target_node["inDomain"]:
                yield scrapy.Request(clean_url, callback=self.parse)


    # ------------------------------------------------------
    def get_or_create_node(self, url: str) -> int:
        if url in self.url_to_id:
            return self.url_to_id[url]

        parsed = urlparse(url)
        in_domain = parsed.netloc == self.domain

        path = parsed.path.lstrip("/") or "index"
        ext = path.split(".")[-1].lower()
        is_data = ext in FILE_EXTS

        node_id = len(self.nodes)

        # -------- DATA NODE --------
        if is_data:
            node = {
                "id": node_id,
                "url": path if in_domain else url,
                "content": "data",
                "contentType": ext,
                "localPath": None,
                "inDomain": in_domain
            }

        # -------- PAGE / INTERNAL --------
        elif in_domain:
            node = {
                "id": node_id,
                "url": path,
                "content": "page",
                "inDomain": True,
                "isOrphan": True,
                "isDeadend": True
            }

        # -------- PAGE / EXTERNAL --------
        else:
            node = {
                "id": node_id,
                "url": url,
                "content": "page",
                "inDomain": False
            }

        self.nodes.append(node)
        self.url_to_id[url] = node_id
        return node_id

    # -----------------------------------------------------
    def save_file(self, response):
        node_id = response.meta["node_id"]
        node = self.nodes[node_id]

        filename = os.path.basename(urlparse(response.url).path)
        filepath = self.files_dir / filename

        with open(filepath, "wb") as f:
            f.write(response.body)

        node["localPath"] = str(filepath.relative_to(self.domain_dir))
        node["httpStatus"] = response.status

        self.logger.info(f"Downloaded: {filepath}")


    # -----------------------------------------------------
    def save_csv_report(self):
        '''
        file_id     ID súboru
        filename	názov súboru 
        file_ext	prípona / formát 
        page_id     ID stránky, kde sa súbor nachádza
        page_url	URL stránky, kde sa súbor nachádza
        file_path	cesta k uloženému súboru (downloads/<domain>/files/...)
        file_size 	veľkosť súboru v bajtoch
        mime_type 	MIME typ súboru 
        '''
        csv_path = self.domain_dir / "report.csv"

        with open(csv_path, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.writer(csvfile)

            writer.writerow([
                "file_id",
                "filename",
                "file_ext",
                "page_id",
                "page_url",
                "file_path",
                "file_size",
                "mime_type"
            ])

            # pre každý uzol, ktorý je dátový súbor
            for node in self.nodes:
                if node["content"] != "data":
                    continue

                file_id = node["id"]
                if node.get("localPath"):
                    file_path = self.domain_dir / node["localPath"]
                else:
                    file_path = self.files_dir / os.path.basename(node["url"])
                
                filename = file_path.name if file_path.exists() else os.path.basename(node["url"])
                file_ext = node.get("contentType", "")
                file_size = file_path.stat().st_size if file_path.exists() else ""
                mime_type = mimetypes.guess_type(filename)[0] or ""

                # nájdi stránky, ktoré na tento súbor odkazujú
                for src, dst in self.edges:
                    if dst == file_id:
                        page = self.nodes[src]

                        writer.writerow([
                            file_id,
                            filename,
                            file_ext,
                            page["id"],
                            page["url"],
                            str(file_path.relative_to(self.domain_dir)) if file_path.exists() else "",
                            file_size,
                            mime_type
                        ])

        print(f"CSV report uložený: {csv_path}")


    # -----------------------------------------------------
    def closed(self, reason):
        """Uloženie JSON + CSV."""
        self._finalize_graph()

        layout = {
            "nodes": self.nodes,
            "edges": [list(e) for e in sorted(self.edges)]
        }

        output_path = self.domain_dir / "layout.json"
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(layout, f, indent=2, ensure_ascii=False)

        print(f"\nlayout.json uložený: {output_path}\n")

        self.save_csv_report()

        print("\n--- CRAWLING UKONČENÝ ---")
        print(f"Stránky celkom: {self.pages_crawled}")
        print(f"Súbory celkom: {self.files_found}")
        print(f"Uzly: {len(self.nodes)}")
        print(f"Vzťahy (edges): {len(self.edges)}")
        print("------------------------\n")


    # -----------------------------------------------------
    def _finalize_graph(self):
        incoming = {}
        outgoing = {}

        for node in self.nodes:
            if node["content"] == "page" and node["inDomain"]:
                incoming[node["id"]] = 0
                outgoing[node["id"]] = 0

        for a, b in self.edges:
            if a in outgoing:
                outgoing[a] += 1
            if b in incoming:
                incoming[b] += 1

        for node in self.nodes:
            if node["content"] == "page" and node["inDomain"]:
                node_id = node["id"]
                node["isOrphan"] = incoming[node_id] == 0
                node["isDeadend"] = outgoing[node_id] == 0


# ---------------------------------------
# MAIN
# ---------------------------------------
def main():

    process = CrawlerProcess(settings={
        "USER_AGENT": "Mozilla/5.0",
        "ROBOTSTXT_OBEY": True,
        "DOWNLOAD_DELAY": 0.5,

        "LOG_ENABLED": False,
    })

    
    for domain in DOMAINS:
        print(f"\nSpracovávam doménu: {domain}\n")
        process.crawl(LayoutSpider, domain=domain)

    process.start()

if __name__ == "__main__":
    main()
