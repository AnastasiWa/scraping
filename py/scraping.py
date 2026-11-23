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
    "www.hbu.sk",
]
FILE_EXTS = ["pdf", "doc", "docx", "xls", "xlsx", "csv", "xml"]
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
# SPIDER WITH RESUME SUPPORT & VOL5 PATH
# ---------------------------------------------------------

class LayoutSpider(scrapy.Spider):
    name = "layoutSpider"

    def __init__(self, domain=None, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.domain = domain
        self.base_domain = domain.replace("www.", "")
        self.allowed_domains = [self.base_domain]

        # === DIRECTORIES (Zmenené na downloads/vol5/<domain>) ===
        self.domain_dir = PROJECT_ROOT / "downloads" / "vol5" / domain
        self.layout_path = self.domain_dir / "layout.json"
        #pre stiahnute dokumenty
        self.files_dir = self.domain_dir / "files"

        if DOWNLOAD_FILES:
            os.makedirs(self.files_dir, exist_ok=True)

        # Dočasné priečinky pre incremental (restart) ukladanie
        self.tmp_nodes_dir = self.domain_dir / "tmp_nodes"
        self.tmp_edges_dir = self.domain_dir / "tmp_edges"
        os.makedirs(self.tmp_nodes_dir, exist_ok=True)
        os.makedirs(self.tmp_edges_dir, exist_ok=True)

        # Pamäťové štruktúry
        self.nodes = {}
        self.edges = set()
        self.url_to_id = {}

        # Kontrolné premenné
        self.pages_crawled = 0
        self.files_found = 0

        # Obnovenie stavu z predchádzajúceho behu (ak existuje)
        self._restore_state()

    # -----------------------------------------------------
    # ATOMIC WRITE
    # -----------------------------------------------------
    def atomic_write(self, path: Path, data):
        tmp_path = path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp_path, path)

    # -----------------------------------------------------
    # RESTORE STATE
    # -----------------------------------------------------
    def _restore_state(self):
        # Načítanie uzlov z disku
        for file in self.tmp_nodes_dir.glob("node*.json"):
            with open(file, "r", encoding="utf-8") as f:
                node = json.load(f)
                self.nodes[node["id"]] = node
                self.url_to_id[node["url"]] = node["id"]

        # Načítanie hrán z disku
        for file in self.tmp_edges_dir.glob("edge*.json"):
            with open(file, "r", encoding="utf-8") as f:
                edge = tuple(json.load(f))
                self.edges.add(edge)

        if self.nodes:
            print(f"[RESTART] Úspešne obnovené: nodes={len(self.nodes)}, edges={len(self.edges)}")

    # -----------------------------------------------------
    # START REQUESTS
    # -----------------------------------------------------
    def start_requests(self):
        if not self.nodes:
            yield scrapy.Request(f"https://{self.domain}", callback=self.parse)
            return

        crawled_count = 0
        for node in self.nodes.values():
            if (
                node["content"] == "page"
                and node["inDomain"]
                and not node.get("isCrawled", False)
            ):
                crawled_count += 1
                yield scrapy.Request(node["url"], callback=self.parse, dont_filter=True)
        
        print(f"[RESTART] Pokračujem v crawlovaní. Zostáva spracovať {crawled_count} stránok.")

        if crawled_count == 0:
            yield scrapy.Request(f"https://{self.domain}", callback=self.parse, dont_filter=True)

    # -----------------------------------------------------
    # NODE FACTORY
    # -----------------------------------------------------
    def get_or_create_node(self, url: str) -> int:
        parsed = urlparse(url)
        clean_url = parsed._replace(fragment="").geturl()

        if clean_url in self.url_to_id:
            return self.url_to_id[clean_url]

        netloc = parsed.netloc.replace("www.", "")
        in_domain = netloc.endswith(self.base_domain)

        path = parsed.path or "/"
        ext = path.split(".")[-1].lower() if "." in path else ""   #posledna cast cesty - napr prípona
        is_data = ext in FILE_EXTS

        # priradenie ID uzla, funguje aj pri restarte
        node_id = getattr(self, "next_id", max(self.nodes.keys()) + 1 if self.nodes else 0)
        self.next_id = node_id + 1

        # -------- DATA NODE --------
        if is_data:
            node = {
                "id": node_id,
                "url": clean_url,
                "content": "data",
                "contentType": ext,
                "filename": os.path.basename(parsed.path),
                "size": None,
                "mimeType": None,
                "localPath": None,
                "inDomain": in_domain,
                "isDeadend": True,
                "isTerminal": True
            }

        # -------- PAGE / INTERNAL --------
        elif in_domain:
            node = {
                "id": node_id,
                "url": clean_url,
                "content": "page",
                "inDomain": True,
                "isOrphan": True,
                "isDeadend": True,
                "isTerminal": True
            }

        # -------- PAGE / EXTERNAL --------
        else:
            node = {
                "id": node_id,
                "url": clean_url,
                "content": "page",
                "inDomain": False,
                "domain": parsed.netloc,
                "isTerminal": True
            }

        # ulozenie do pamate
        self.nodes[node_id] = node
        self.url_to_id[clean_url] = node_id

        # docasna cesta k suboru na disku
        node_path = self.tmp_nodes_dir / f"node{node_id:06d}.json"

        # uloyenie uzla na disk, aby sa pri pade nestratil
        self.atomic_write(node_path, node)

        return node_id

    # -----------------------------------------------------
    # EDGE WRITE
    # -----------------------------------------------------
    def write_edge(self, edge: tuple):
        # kontrola duplicit
        if edge in self.edges:
            return

        self.edges.add(edge)
        edge_id = len(self.edges) - 1
        edge_path = self.tmp_edges_dir / f"edge{edge_id:06d}.json"
        # zapis na disk
        self.atomic_write(edge_path, list(edge))

    # -----------------------------------------------------
    # PARSE
    # -----------------------------------------------------
    def parse(self, response):
        self.pages_crawled += 1
        if self.pages_crawled % 100 == 0:
            print(f"\n[CRAWLER] Spracovaných stránok: {self.pages_crawled} | Aktuálna: {response.url}\n")

        current_id = self.get_or_create_node(response.url)
        # current_node je referencia
        current_node = self.nodes[current_id]

        if current_node.get("isCrawled"):
            return

        current_node["httpStatus"] = response.status
        current_node["isCrawled"] = True

        node_path = self.tmp_nodes_dir / f"node{current_id:06d}.json"
        self.atomic_write(node_path, current_node)

        # zoznam vsetkych najdenych href retazcov
        links = response.css("a::attr(href)").getall()

        for href in links:
            if href.startswith(("mailto:", "javascript:", "tel:")):
                continue

            # spracovanie cieloveho odkazu a vytvorenie hrany
            full_url = urljoin(response.url, href)
            target_id = self.get_or_create_node(full_url)

            edge = (current_id, target_id)
            self.write_edge(edge)

            target_node = self.nodes[target_id]

            target_node["isOrphan"] = False
            current_node["isDeadend"] = False

            self.atomic_write(self.tmp_nodes_dir / f"node{target_id:06d}.json", target_node)
            self.atomic_write(self.tmp_nodes_dir / f"node{current_id:06d}.json", current_node)

            target_url = target_node["url"]

            if target_node["content"] == "data":
                self.files_found += 1
                print(f"[FILE] Nájdený súbor #{self.files_found}: {target_url}")

            if (
                DOWNLOAD_FILES
                and target_node["content"] == "data"
                # subor este nebol stiahnuty
                and target_node.get("localPath") is None
            ):
                yield scrapy.Request(
                    target_url,
                    callback=self.save_file,
                    meta={"node_id": target_id},
                    # vypnutie duplicit pre viacnasobne stiahovanie
                    dont_filter=True
                )

            # rekuryivne pokracovanie v crawlovani stranok
            if (
                target_node["content"] == "page"
                and target_node["inDomain"]
                and not target_node.get("isCrawled", False)
            ):
                yield scrapy.Request(target_url, callback=self.parse)

    # -----------------------------------------------------
    # SAVE FILE
    # -----------------------------------------------------
    def save_file(self, response):
        node_id = response.meta["node_id"]
        node = self.nodes[node_id]

        filename = os.path.basename(urlparse(response.url).path)
        filepath = self.files_dir / filename

        with open(filepath, "wb") as f:
            f.write(response.body)

        node["localPath"] = str(filepath.relative_to(self.domain_dir))
        node["size"] = len(response.body)
        node["httpStatus"] = response.status
        node["mimeType"] = response.headers.get("Content-Type", b"").decode()

        node_path = self.tmp_nodes_dir / f"node{node_id:06d}.json"
        self.atomic_write(node_path, node)

        self.logger.info(f"Downloaded: {filepath}")

    # -----------------------------------------------------
    # FINALIZE GRAPH
    # -----------------------------------------------------
    def _finalize_graph(self):
        nodes = []
        edges = []

        for file in sorted(self.tmp_nodes_dir.glob("node*.json")):
            with open(file, "r", encoding="utf-8") as f:
                nodes.append(json.load(f))

        for file in sorted(self.tmp_edges_dir.glob("edge*.json")):
            with open(file, "r", encoding="utf-8") as f:
                edges.append(json.load(f))

        layout = {
            "nodes": nodes,
            "edges": edges
        }

        # zapis layoutu do suboru pomocou docasneho suboru 
        tmp_path = self.layout_path.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(layout, f, indent=2, ensure_ascii=False)

        os.replace(tmp_path, self.layout_path)
        print(f"[FINALIZED] layout.json vytvorený ({len(nodes)} nodes, {len(edges)} edges)")

    # -----------------------------------------------------
    # CSV REPORT
    # -----------------------------------------------------
    def save_csv_report(self):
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

            for node in self.nodes.values():
                if node["content"] != "data":
                    continue

                file_id = node["id"]
                file_path = None
                if node.get("localPath"):
                    file_path = self.domain_dir / node["localPath"]

                filename = os.path.basename(node["url"])
                file_ext = node.get("contentType", "")
                file_size = file_path.stat().st_size if file_path and file_path.exists() else ""
                mime_type = mimetypes.guess_type(filename)[0] or ""

                # parovanie suboru s web strankou
                for src, dst in self.edges:
                    if dst == file_id:
                        page = self.nodes.get(src)
                        if not page:
                            continue

                        writer.writerow([
                            file_id,
                            filename,
                            file_ext,
                            page["id"],
                            page["url"],
                            str(file_path.relative_to(self.domain_dir)) if file_path and file_path.exists() else "",
                            file_size,
                            mime_type
                        ])

        print(f"CSV report uložený: {csv_path}")

    # -----------------------------------------------------
    # CLOSED
    # -----------------------------------------------------
    def closed(self, reason):
        print("\n--- FINALIZING GRAPH ---")
        self._finalize_graph()
        self.save_csv_report()

        print("\n--- CRAWLING UKONČENÝ ---")
        print(f"Stránky celkom: {self.pages_crawled}")
        print(f"Súbory celkom: {self.files_found}")
        print(f"Nodes: {len(self.nodes)}")
        print(f"Edges: {len(self.edges)}")
        print("------------------------\n")


# ---------------------------------------------------------
# MAIN
# ---------------------------------------------------------

def main():
    for domain in DOMAINS:
        print(f"\nSpracovávam doménu: {domain} (vol5)\n")
        process = CrawlerProcess(settings={
            "USER_AGENT": "Mozilla/5.0",
            "ROBOTSTXT_OBEY": True,
            "DOWNLOAD_DELAY": 0.5,
            "LOG_ENABLED": False,
        })
        process.crawl(LayoutSpider, domain=domain)
        process.start()


if __name__ == "__main__":
    main()