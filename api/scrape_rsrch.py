import logging
import json
import random
from http.server import BaseHTTPRequestHandler
from typing import List, Dict, Any, Set
from dotenv import load_dotenv
from datetime import datetime
import re

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Load environment variables
load_dotenv()


def fetch_rsrch_links(limit: int = None) -> List[Dict[str, Any]]:
    """
    Fetches links from ishanshah.me/reading (formerly rsrch.space).
    Extracts structured data from the Next.js SSR payload.
    """
    import httpx

    logger.info("Fetching links from ishanshah.me/reading...")

    try:
        response = httpx.get(
            "https://www.ishanshah.me/reading", timeout=60.0, follow_redirects=True
        )
        response.raise_for_status()

        html = response.text
        scripts = re.findall(
            r'<script>self\.__next_f\.push\(\[1,"(.*?)"\]\)</script>', html, re.DOTALL
        )

        for content in scripts:
            if "notion_timestamp" not in content:
                continue

            decoded = json.loads('"' + content + '"')
            arr_start = decoded.find('[{"url":"')
            if arr_start < 0:
                continue

            bracket_count = 0
            for j in range(arr_start, len(decoded)):
                if decoded[j] == "[":
                    bracket_count += 1
                elif decoded[j] == "]":
                    bracket_count -= 1
                    if bracket_count == 0:
                        entries = json.loads(decoded[arr_start : j + 1])
                        break
            else:
                continue

            if limit:
                entries = entries[:limit]

            links = []
            for entry in entries:
                url = entry.get("url", "")
                if not url:
                    continue

                domain_match = re.search(r"https?://([^/]+)", url)
                domain = domain_match.group(1).replace("www.", "") if domain_match else ""

                ts = entry.get("notion_timestamp", "")
                links.append({
                    "url": url,
                    "title": entry.get("title", ""),
                    "date": ts[:10] if ts else datetime.now().strftime("%Y-%m-%d"),
                    "domain": domain,
                })

            logger.info(f"Extracted {len(links)} links from ishanshah.me/reading")
            return links

        logger.error("Could not find entries in page payload")
        return []

    except Exception as e:
        logger.error(f"Error fetching ishanshah.me/reading: {e}")
        return []


def get_existing_urls_from_supabase() -> Set[str]:
    """
    Fetches all existing URLs from Supabase 'scrape' table.
    """
    from utils.notion_supabase_sync import supabase_client

    existing_urls = set()
    try:
        logger.info("Fetching existing URLs from 'scrape' table...")
        response = supabase_client.table("scrape").select("url").execute()
        for item in response.data:
            if item.get("url"):
                existing_urls.add(item["url"])
        logger.info(f"Found {len(existing_urls)} existing URLs in Supabase")
        return existing_urls
    except Exception as e:
        logger.error(f"Error fetching existing URLs from Supabase: {e}")
        return set()


def categorize_and_sync_links(unique_links: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Prepares and syncs new links to the 'scrape' table in Supabase.
    """
    from utils.notion_supabase_sync import supabase_client

    items_to_insert = []
    for link in unique_links:
        item_data = {
            "title": link.get("title"),
            "url": link.get("url"),
            "domain": link.get("domain"),
            "original_date": link.get("date"),
            "authors": None,
        }
        items_to_insert.append(item_data)

    stats = {"items_synced": 0, "items_failed": 0}
    if not items_to_insert:
        return stats

    try:
        logger.info(
            f"Inserting {len(items_to_insert)} new items into 'scrape' table..."
        )
        # This performs an "INSERT...ON CONFLICT DO NOTHING"
        supabase_client.table("scrape").upsert(
            items_to_insert, on_conflict="url"
        ).execute()

        stats["items_synced"] = len(items_to_insert)
        logger.info(f"✅ Sync complete: {stats['items_synced']} items inserted.")
    except Exception as e:
        logger.error(f"❌ Failed to insert items: {e}")
        stats["items_failed"] = len(items_to_insert)

    return stats

def run_scrape_and_sync(limit: int = 1000) -> Dict[str, Any]:
    """
    Scrape ishanshah.me/reading and sync new links to Supabase.
    """
    try:
        logger.info("Starting reading list scrape and sync...")

        scraped_links = fetch_rsrch_links(limit=limit)

        if len(scraped_links) < 100:
            logger.warning(
                f"Only {len(scraped_links)} entries scraped — site format may have changed"
            )

        existing_urls = get_existing_urls_from_supabase()

        unique_links = []
        duplicate_count = 0
        for link in scraped_links:
            url = link.get("url")
            if url and url not in existing_urls:
                unique_links.append(link)
            else:
                duplicate_count += 1

        logger.info(f"{len(unique_links)} new, {duplicate_count} duplicates")

        random.shuffle(unique_links)
        sync_stats = categorize_and_sync_links(unique_links)

        result = {
            "status": "success",
            "total_scraped": len(scraped_links),
            "total_existing_in_db": len(existing_urls),
            "total_duplicates": duplicate_count,
            "total_unique": len(unique_links),
            "sync_stats": sync_stats,
        }
        if len(scraped_links) < 100:
            result["warning"] = "low scrape count — site format may have changed"
        return result

    except Exception as e:
        logger.error(f"Error in scrape_rsrch process: {e}")
        return {"status": "error", "error": str(e)}


class handler(BaseHTTPRequestHandler):
    """Handler for scraping ishanshah.me/reading and syncing to Supabase."""

    def do_GET(self) -> None:
        """Handle GET requests."""

        try:
            # Parse query parameters for limit
            from urllib.parse import urlparse, parse_qs

            parsed_url = urlparse(self.path)
            query_params = parse_qs(parsed_url.query)

            # Get limit from query params (default: None = no limit)
            # Use limit=1000 for cron job to prevent timeouts
            limit_param = query_params.get("limit", [None])[0]
            limit = int(limit_param) if limit_param else 1000

            # Run the scraping and syncing process
            response_data = run_scrape_and_sync(limit=limit)

            self.send_response(200)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(response_data, indent=2).encode())

        except Exception as e:
            logger.error(f"Error in scrape_rsrch handler: {e}")

            error_response = {"status": "error", "error": str(e)}

            self.send_response(500)
            self.send_header("Content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(error_response).encode())
