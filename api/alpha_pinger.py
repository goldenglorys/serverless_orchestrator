import logging
import json
from http.server import BaseHTTPRequestHandler
from typing import Dict, Any

from utils.notion_supabase_sync import (
    main as sync_data,
    ping_supabase_table,
    supabase_client,
)
from utils.notify import send_telegram_message
from dotenv import load_dotenv

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scrape_rsrch import run_scrape_and_sync
from scrape_chinese_frontier import run_scrape_and_sync as sync_chinese_frontier

logging.basicConfig(level=logging.INFO)
load_dotenv()


def _ping_and_get_status(client: Any, table_name: str, account_name: str) -> Dict[str, Any]:
    try:
        ping_result = ping_supabase_table(client, table_name)
        if ping_result is None:
            raise ConnectionError(f"Failed to connect to {account_name} table {table_name}")
        return {"status": "success", "records_fetched": len(ping_result)}
    except Exception as e:
        logging.error(f"Error pinging {account_name} table '{table_name}': {e}")
        return {"status": "error", "records_fetched": None}


class handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        sync_status = "success"

        scrape_status = _ping_and_get_status(supabase_client, "scrape", "account_1")

        # 1. Notion → Supabase sync
        sync_stats = {"papers_synced": 0, "links_synced": 0}
        try:
            sync_stats = sync_data()
        except Exception as e:
            logging.error(f"Notion sync failed: {e}")
            sync_status = "error"

        # 2. Reading list scrape (ishanshah.me/reading)
        scrape_rsrch_stats = {"status": "not_run"}
        try:
            scrape_rsrch_stats = run_scrape_and_sync(limit=1000)
        except Exception as e:
            logging.error(f"Reading list scrape failed: {e}")
            scrape_rsrch_stats = {"status": "error", "error": str(e)}

        # 3. Chinese Frontier scrape
        chinese_frontier_stats = {"status": "not_run"}
        try:
            chinese_frontier_stats = sync_chinese_frontier()
        except Exception as e:
            logging.error(f"Chinese Frontier scrape failed: {e}")
            chinese_frontier_stats = {"status": "error", "error": str(e)}

        # Single combined notification
        rs = scrape_rsrch_stats
        cf = chinese_frontier_stats
        ns = sync_stats
        errors = []
        if sync_status == "error":
            errors.append("Notion sync")
        if rs.get("status") == "error":
            errors.append("Reading list")
        if cf.get("status") == "error":
            errors.append("Chinese Frontier")

        msg = (
            f"Alpha sync done\n"
            f"Notion: {ns.get('papers_synced', 0)}p {ns.get('links_synced', 0)}l | "
            f"Reading: +{rs.get('sync_stats', {}).get('items_synced', 0)}/{rs.get('total_scraped', 0)} | "
            f"CN: +{cf.get('inserted', 0)}/{cf.get('scraped', 0)}"
        )
        if errors:
            msg += f"\nFailed: {', '.join(errors)}"
        if rs.get("warning"):
            msg += f"\n⚠ {rs['warning']}"
        send_telegram_message(msg)

        self.send_response(200)
        self.send_header("Content-type", "application/json")
        self.end_headers()

        self.wfile.write(json.dumps({
            "supabase_ping": {"scrape_table": scrape_status},
            "notion_supabase_sync": {"status": sync_status, "stats": sync_stats},
            "rsrch_space_scraping": scrape_rsrch_stats,
            "chinese_frontier_scraping": chinese_frontier_stats,
        }).encode())
