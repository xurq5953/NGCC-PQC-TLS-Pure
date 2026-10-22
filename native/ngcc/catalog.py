"""Collect the complete official signature/KEM catalogue without changing sources."""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import re
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / "ngcc-pilot"
HOST = "https://www.niccs.org.cn"
CATEGORIES = {"signature": ("sig", "R1DigitalSignature"), "kem": ("kem", "R1KeyEncapsulation")}


def save(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def retrieve(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "NGCC-PQC-TLS source collector"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read()


def catalogue(refresh: bool = False, *, key_exchange: bool = False) -> list[dict]:
    rows = []
    categories = {"key_exchange": ("key-exchange", "R1KeyExchange")} if key_exchange else CATEGORIES
    for kind, (short, category) in categories.items():
        url = f"{HOST}/niccs/{category}/pc/list.html"
        page = PILOT / f"official-{short}-list.html"
        if refresh or not page.exists():
            page.write_bytes(retrieve(url))
        match = re.search(r"var articleList\s*=\s*(\[.*?\]);", page.read_text(encoding="utf-8"), re.S)
        if not match:
            raise RuntimeError(f"Missing official article list: {url}")
        articles = json.loads(match[1])
        for rank, article in enumerate(articles, 1):
            attachment = article["articleFiles"][0]
            source_url = HOST + urllib.parse.quote(attachment["filePath"], safe="/+")
            rows.append({
                "kind": kind,
                "official_rank": rank,
                "official_title": article["title"],
                "family": attachment["fileName"].removesuffix(".zip"),
                "source_url": source_url,
                "archive": "downloads/" + attachment["fileName"],
                "listing_url": url,
            })
    return rows


def download(row: dict) -> dict:
    path = PILOT / row["archive"]
    path.parent.mkdir(exist_ok=True)
    try:
        if not path.exists():
            data = retrieve(row["source_url"])
            temporary = path.with_suffix(".part")
            temporary.write_bytes(data)
            if not zipfile.is_zipfile(temporary):
                raise RuntimeError("Official attachment is not a ZIP archive")
            temporary.replace(path)
        data = path.read_bytes()
        return {**row, "archive_sha256": hashlib.sha256(data).hexdigest(), "archive_size_bytes": len(data), "download_status": "pass"}
    except Exception as error:
        return {**row, "download_status": "blocked", "download_error": str(error)}


def audit(row: dict) -> dict:
    path = PILOT / row["archive"]
    if not path.exists():
        return {**row, "audit_status": "blocked", "audit_reason": "Official archive download unavailable"}
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        code = [n for n in names if n.lower().endswith((".c", ".h", ".cpp", ".cc", ".rs", "makefile", "cmakelists.txt"))]
        reference = [n for n in code if re.search(r"reference|(?:^|/)ref(?:/|_)|(?:^|/)ref\.", n, re.I)]
        nested = [n for n in names if n.lower().endswith((".zip", ".rar", ".7z", ".tar.gz"))]
        hits = {}
        for name in reference:
            info = archive.getinfo(name)
            if info.file_size > 4_000_000:
                continue
            content = archive.read(name).decode("utf-8", errors="replace")
            selected = []
            for line_number, line in enumerate(content.splitlines(), 1):
                if re.search(r"pseudoXOF|pseudohash|sm3hash|USE_ICCS|USE_SHA3|USE_API_PKC|ICCS|shake(?:128|256)|sha3_|AVX2|immintrin", line):
                    selected.append(f"{line_number}: {line.strip()}"[:400])
            if selected:
                hits[name] = selected[:35]
        return {
            **row,
            "audit_status": "review_required",
            "source_file_count": len(code),
            "reference_file_count": len(reference),
            "reference_files": reference,
            "nested_archives": nested,
            "reference_hash_evidence": hits,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("fetch", "audit", "key-exchange"))
    parser.add_argument("--refresh", action="store_true")
    args = parser.parse_args()
    rows = catalogue(args.refresh, key_exchange=args.action == "key-exchange")
    if args.action in {"fetch", "key-exchange"}:
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(download, rows))
        target = "catalogue-key-exchange.json" if args.action == "key-exchange" else "full-catalogue.json"
        save(PILOT / target, {"source": f"{HOST}/niccs/Round1Additional/pc/list.html", "algorithms": rows})
        if args.action == "key-exchange":
            save(
                PILOT / "reports/key-exchange-reference-audit.json",
                {"note": "Independent key-exchange submissions; these are not KEMs and are not registered through the current KEM ABI.", "algorithms": [audit(row) for row in rows]},
            )
    else:
        locked = json.loads((PILOT / "full-catalogue.json").read_text(encoding="utf-8"))["algorithms"]
        rows = [audit(row) for row in locked]
        save(PILOT / "reports/reference-audit.json", {"note": "Search evidence only; selected runtime call paths require manual review.", "algorithms": rows})
    print(
        json.dumps(
            [{k: r.get(k) for k in ("kind", "official_rank", "family", "archive_size_bytes", "download_status", "download_error", "reference_file_count")} for r in rows], ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
