#!/bin/bash
# DISCORD WIRE — Cron-friendly update script
# Usage: ./update.sh
# Cron:  */30 * * * * /Users/yari/.openclaw/workspace/discord-news/update.sh >> /tmp/discord-wire.log 2>&1

cd "$(dirname "$0")"
echo "[$(date)] Starting Discord Wire update..."
python3 scraper.py
echo "[$(date)] Done."
