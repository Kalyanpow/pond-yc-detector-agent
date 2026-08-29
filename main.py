import asyncio
import logging
import os
import sqlite3
from datetime import datetime
from typing import Optional, Dict, Any, List

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Response
from slack_sdk.web.async_client import AsyncWebClient
import uvicorn

load_dotenv()

SLACK_BOT_TOKEN = os.getenv("SLACK_BOT_TOKEN", "")
SLACK_CHANNEL_ID = os.getenv("SLACK_CHANNEL_ID", "")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL_SECONDS", "30"))
DATABASE_PATH = os.getenv("DATABASE_PATH", "database.db")
PORT = int(os.getenv("PORT", "8080"))

YC_ALGOLIA_URL = "https://45bwzj1sgc-dsn.algolia.net/1/indexes/YCCompany_production/query"
YC_ALGOLIA_HEADERS = {
    "X-Algolia-Application-Id": "45BWZJ1SGC",
    "X-Algolia-API-Key": "9fa35e076751214300326dbebbe45952",
    "Content-Type": "application/json"
}

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("PondAgent")

app = FastAPI(title="Pond YC/Speedrun Detector Agent")
slack_client = AsyncWebClient(token=SLACK_BOT_TOKEN)

HEALTH_STATE = {
    "status": "healthy",
    "start_time": datetime.utcnow(),
    "last_successful_poll": None,
    "total_detected": 0
}

def init_db():
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tracked_entities (
            entity_id TEXT PRIMARY KEY,
            company_name TEXT NOT NULL,
            batch_cohort TEXT NOT NULL,
            primary_source TEXT NOT NULL,
            detection_status TEXT NOT NULL,
            founder_handle TEXT,
            original_post_url TEXT,
            company_url TEXT,
            raw_description TEXT,
            first_detected_at TEXT NOT NULL,
            slack_alert_sent INTEGER NOT NULL
        )
    """)
    conn.commit()
    conn.close()

def is_entity_seen(entity_id: str, detection_status: str) -> bool:
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT detection_status FROM tracked_entities WHERE entity_id = ?", (entity_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return False
    if row[0] == "EARLY_SIGNAL" and detection_status == "CONFIRMED_OFFICIAL":
        return False
    return True

def record_entity(entity: Dict[str, Any]):
    conn = sqlite3.connect(DATABASE_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        INSERT OR REPLACE INTO tracked_entities 
        (entity_id, company_name, batch_cohort, primary_source, detection_status, 
         founder_handle, original_post_url, company_url, raw_description, first_detected_at, slack_alert_sent)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
    """, (
        entity["entity_id"],
        entity["company_name"],
        entity["batch_cohort"],
        entity["primary_source"],
        entity["detection_status"],
        entity.get("founder_handle"),
        entity.get("original_post_url"),
        entity.get("company_url"),
        entity.get("raw_description"),
        entity["first_detected_at"],
    ))
    conn.commit()
    conn.close()

def build_slack_payload(entity: Dict[str, Any]) -> Dict[str, Any]:
    if entity["detection_status"] == "EARLY_SIGNAL":
        return {
            "channel": SLACK_CHANNEL_ID,
            "blocks": [
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": "EARLY YC SIGNAL — Founder Announced Before YC 🔥", "emoji": True}
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Company:*\n{entity['company_name']}"},
                        {"type": "mrkdwn", "text": f"*Founder:*\n{entity.get('founder_handle', 'N/A')}"},
                        {"type": "mrkdwn", "text": f"*Batch:*\n{entity['batch_cohort']}"},
                        {"type": "mrkdwn", "text": f"*Source:*\n{entity['primary_source']}"}
                    ]
                },
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": "*Status:*\n⚡ Founder announced / not yet officially announced by YC"}
                },
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*Original post:*\n\n{entity.get('raw_description', '')}"}
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Original post:*\n{entity.get('original_post_url', '#')}"},
                        {"type": "mrkdwn", "text": f"*Company:*\n{entity.get('company_url', '#')}"}
                    ]
                },
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": f"Detected: {entity['first_detected_at']}"}]
                }
            ]
        }
    else:
        return {
            "channel": SLACK_CHANNEL_ID,
            "blocks": [
                {
                    "type": "header",
                    "text": {"type": "plain_text", "text": "NEW YC COMPANY", "emoji": True}
                },
                {
                    "type": "section",
                    "fields": [
                        {"type": "mrkdwn", "text": f"*Company:*\n{entity['company_name']}"},
                        {"type": "mrkdwn", "text": f"*Batch:*\n{entity['batch_cohort']}"},
                        {"type": "mrkdwn", "text": f"*Source:*\n{entity['primary_source']}"},
                        {"type": "mrkdwn", "text": f"*Status:*\n✅ Confirmed by YC"}
                    ]
                },
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*Description:*\n{entity.get('raw_description', 'N/A')}"}
                },
                {
                    "type": "section",
                    "text": {"type": "mrkdwn", "text": f"*YC Profile:*\n{entity.get('original_post_url', '#')}"}
                },
                {
                    "type": "context",
                    "elements": [{"type": "mrkdwn", "text": f"Detected: {entity['first_detected_at']}"}]
                }
            ]
        }

async def dispatch_slack_alert(entity: Dict[str, Any]):
    if not SLACK_BOT_TOKEN or not SLACK_CHANNEL_ID:
        logger.warning(f"Slack token/channel missing. Skipping dispatch for {entity['company_name']}")
        return
    payload = build_slack_payload(entity)
    try:
        response = await slack_client.chat_postMessage(**payload)
        if response["ok"]:
            logger.info(f"Successfully posted alert to Slack for {entity['company_name']}")
        else:
            logger.error(f"Slack post error: {response['error']}")
    except Exception as e:
        logger.error(f"Exception posting to Slack: {e}")

async def poll_yc_directory(client: httpx.AsyncClient):
    payload = {"params": "query=&hitsPerPage=20"}
    try:
        res = await client.post(YC_ALGOLIA_URL, headers=YC_ALGOLIA_HEADERS, json=payload, timeout=10.0)
        if res.status_code == 200:
            hits = res.json().get("hits", [])
            for hit in hits:
                slug = hit.get("slug")
                if not slug:
                    continue
                entity_id = f"yc-{slug}"
                if not is_entity_seen(entity_id, "CONFIRMED_OFFICIAL"):
                    entity = {
                        "entity_id": entity_id,
                        "company_name": hit.get("name", "Unknown Labs"),
                        "batch_cohort": hit.get("batch", "YC S26"),
                        "primary_source": "YC Directory",
                        "detection_status": "CONFIRMED_OFFICIAL",
                        "founder_handle": None,
                        "original_post_url": f"https://www.ycombinator.com/companies/{slug}",
                        "company_url": hit.get("website", f"https://www.ycombinator.com/companies/{slug}"),
                        "raw_description": hit.get("one_liner", "No description provided."),
                        "first_detected_at": datetime.utcnow().strftime("%b. %d, %Y, %I:%M %p PT")
                    }
                    record_entity(entity)
                    await dispatch_slack_alert(entity)
                    HEALTH_STATE["total_detected"] += 1
    except Exception as e:
        logger.error(f"Error polling YC Algolia directory: {e}")

async def poll_speedrun_directory(client: httpx.AsyncClient):
    pass

async def poll_social_sources(client: httpx.AsyncClient):
    pass

async def continuous_monitoring_loop():
    logger.info("Initializing Continuous Monitoring Loop...")
    async with httpx.AsyncClient() as client:
        while True:
            try:
                await poll_yc_directory(client)
                await poll_speedrun_directory(client)
                await poll_social_sources(client)
                HEALTH_STATE["last_successful_poll"] = datetime.utcnow().isoformat()
            except Exception as e:
                logger.error(f"Loop error: {e}")
            await asyncio.sleep(POLL_INTERVAL)

@app.on_event("startup")
async def startup_event():
    init_db()
    asyncio.create_task(continuous_monitoring_loop())

@app.get("/health")
async def health_check(response: Response):
    last_poll = HEALTH_STATE["last_successful_poll"]
    is_healthy = last_poll is not None
    response.status_code = 200 if is_healthy else 503
    return {
        "status": "healthy" if is_healthy else "unhealthy",
        "agent": "pond-yc-speedrun-detector",
        "uptime_seconds": (datetime.utcnow() - HEALTH_STATE["start_time"]).total_seconds(),
        "last_successful_poll_utc": last_poll,
        "total_entities_detected": HEALTH_STATE["total_detected"]
    }

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=PORT)
