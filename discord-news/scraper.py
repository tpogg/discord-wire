#!/usr/bin/env python3
"""
DISCORD WIRE — News Scraper & Site Generator
Fetches Discord-related news from multiple sources and generates headlines.json
Run via: python3 scraper.py
Cron:    */30 * * * * cd /path/to/discord-news && python3 scraper.py
"""

import json
import os
import re
import time
import html
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen, Request
from urllib.error import URLError
from urllib.parse import urljoin, quote as urllib_quote
import urllib.parse
import urllib.request

SCRIPT_DIR = Path(__file__).parent
DATA_DIR = SCRIPT_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

HEADERS = {"User-Agent": "DiscordWire/1.0 (news aggregator)"}
TIMEOUT = 15
MAX_AGE_HOURS = 48  # Only keep articles newer than this


def fetch(url):
    """Fetch URL and return text content."""
    try:
        req = Request(url, headers=HEADERS)
        with urlopen(req, timeout=TIMEOUT) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        print(f"  [WARN] Failed to fetch {url}: {e}")
        return None


def fetch_json(url):
    """Fetch URL and return parsed JSON."""
    text = fetch(url)
    if text:
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            print(f"  [WARN] Invalid JSON from {url}")
    return None


def is_fresh(headline, max_hours=MAX_AGE_HOURS):
    """Check if a headline is within the freshness window."""
    ts = headline.get("ts")
    if not ts:
        return True  # If no timestamp, include it (blog posts etc.)
    if isinstance(ts, str):
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            ts = dt.timestamp()
        except:
            return True
    age_hours = (time.time() - ts) / 3600
    return age_hours <= max_hours


def find_image_for_headline(title, category=""):
    """Find a relevant image for a headline using Bing image search (no API key).
    Returns image URL or None. Designed to be fast with a short timeout."""
    try:
        query = re.sub(r'[^a-zA-Z0-9 ]', '', title)[:60]
        # Add context for better results
        if category in ("outage", "outages"):
            query += " server error"
        elif category == "drama":
            query += " controversy"
        else:
            query += " discord app"
        search_url = f"https://www.bing.com/images/search?q={urllib.parse.quote(query)}&first=1&count=5&qft=+filterui:imagesize-large+filterui:license-L2_L3_L4"
        req = Request(search_url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept": "text/html",
        })
        with urlopen(req, timeout=5) as resp:
            html_text = resp.read().decode("utf-8", errors="replace")

        # Extract image URLs from murl parameter
        matches = re.findall(r'murl&quot;:&quot;(https?://[^&]+?\.(jpg|jpeg|png|webp))', html_text, re.IGNORECASE)
        if matches:
            # Return first result
            img_url = matches[0][0]
            # Quick HEAD check to make sure it's accessible (1s timeout)
            head_req = Request(img_url, method="HEAD", headers={"User-Agent": "DiscordWire/1.0"})
            with urlopen(head_req, timeout=2) as head_resp:
                ct = head_resp.headers.get("Content-Type", "")
                if "image" in ct:
                    return img_url
        # Fallback: try more matches
        for m in matches[1:4]:
            try:
                img_url = m[0]
                head_req = Request(img_url, method="HEAD", headers={"User-Agent": "DiscordWire/1.0"})
                with urlopen(head_req, timeout=2) as head_resp:
                    if "image" in head_resp.headers.get("Content-Type", ""):
                        return img_url
            except:
                continue
    except Exception as e:
        print(f"  [WARN] Image search failed: {e}")
    return None


def clean(text):
    """Clean up headline text."""
    if not text:
        return ""
    text = html.unescape(text)
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    # Truncate long headlines
    if len(text) > 120:
        text = text[:117] + "..."
    return text


def relative_time(ts):
    """Convert timestamp to relative time string."""
    if isinstance(ts, str):
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            ts = dt.timestamp()
        except:
            return ts
    diff = time.time() - ts
    if diff < 3600:
        return f"{int(diff/60)}m ago"
    elif diff < 86400:
        return f"{int(diff/3600)}h ago"
    elif diff < 604800:
        return f"{int(diff/86400)}d ago"
    else:
        return datetime.fromtimestamp(ts).strftime("%b %d")


# ── SOURCES ──────────────────────────────────────────────────────────────────

def scrape_discord_status():
    """Scrape Discord status page for incidents."""
    print("[*] Fetching Discord status...")
    headlines = []
    status_info = {"text": "All Systems Operational", "color": "green"}

    # Summary endpoint
    data = fetch_json("https://discordstatus.com/api/v2/summary.json")
    if data:
        indicator = data.get("status", {}).get("indicator", "none")
        desc = data.get("status", {}).get("description", "All Systems Operational")
        status_info["text"] = desc
        if indicator == "none":
            status_info["color"] = "green"
        elif indicator in ("minor", "maintenance"):
            status_info["color"] = "yellow"
        else:
            status_info["color"] = "red"

    # Recent incidents
    data = fetch_json("https://discordstatus.com/api/v2/incidents.json")
    if data:
        for inc in (data.get("incidents") or [])[:5]:
            headlines.append({
                "title": clean(inc.get("name", "Unknown incident")),
                "url": inc.get("shortlink", "https://discordstatus.com"),
                "source": "Discord Status",
                "time": relative_time(inc.get("created_at", "")),
                "ts": inc.get("created_at", ""),
            })

    return headlines, status_info


def scrape_reddit(subreddit, limit=10):
    """Scrape Reddit for Discord-related posts."""
    print(f"[*] Fetching r/{subreddit}...")
    headlines = []
    url = f"https://www.reddit.com/r/{subreddit}/hot.json?limit={limit}"
    data = fetch_json(url)
    if not data:
        return headlines

    for post in data.get("data", {}).get("children", []):
        d = post.get("data", {})
        if d.get("stickied"):
            continue
        title = clean(d.get("title", ""))
        if not title:
            continue
        permalink = "https://www.reddit.com" + d.get("permalink", "")
        created = d.get("created_utc", 0)
        flair = (d.get("link_flair_text") or "").lower()
        headlines.append({
            "title": title,
            "url": permalink,
            "source": f"r/{subreddit}",
            "time": relative_time(created),
            "ts": created,
            "flair": flair,
            "score": d.get("score", 0),
            "comments": d.get("num_comments", 0),
        })

    return headlines


def scrape_discord_blog():
    """Scrape Discord blog for official announcements."""
    print("[*] Fetching Discord blog...")
    headlines = []
    # Try the blog page and parse basic info
    text = fetch("https://discord.com/blog")
    if not text:
        return headlines

    # Extract blog post links — rough pattern matching
    # Look for blog post URLs and titles
    matches = re.findall(
        r'href="(/blog/[^"]+)"[^>]*>([^<]{10,})<',
        text
    )
    seen = set()
    for path, title in matches[:8]:
        title = clean(title)
        if title in seen or len(title) < 15:
            continue
        seen.add(title)
        headlines.append({
            "title": title,
            "url": f"https://discord.com{path}",
            "source": "Discord Blog",
            "time": "recent",
            "ts": time.time(),
        })

    return headlines


# ── CATEGORIZER ──────────────────────────────────────────────────────────────

DRAMA_KEYWORDS = ["ban", "drama", "controversy", "banned", "removed", "exposed",
                   "callout", "toxic", "predator", "grooming", "raid", "nuke",
                   "hack", "hacked", "lawsuit", "sued", "fired", "leak"]
FEATURE_KEYWORDS = ["new feature", "update", "rolling out", "now available",
                     "redesign", "changelog", "nitro", "boost", "activities",
                     "voice", "video", "screen share", "thread", "forum",
                     "announcement", "launched", "introducing"]
BOT_KEYWORDS = ["bot", "mee6", "dyno", "carl", "dank memer", "midjourney",
                "automod", "webhook", "api", "developer", "sdk", "library",
                "discord.py", "discord.js", "interaction", "slash command"]
OUTAGE_KEYWORDS = ["outage", "down", "offline", "503", "500", "degraded",
                    "maintenance", "incident", "latency", "connecting"]
LEAK_KEYWORDS = ["leak", "datamine", "rumor", "upcoming", "unreleased",
                  "found in code", "hidden", "secret", "beta", "experiment",
                  "canary", "data mine"]


def categorize(headline):
    """Assign a category based on keywords."""
    title_lower = headline["title"].lower()
    source = headline.get("source", "").lower()

    if source == "discord status":
        return "outages"

    for kw in DRAMA_KEYWORDS:
        if kw in title_lower:
            return "drama"
    for kw in LEAK_KEYWORDS:
        if kw in title_lower:
            return "leaks"
    for kw in OUTAGE_KEYWORDS:
        if kw in title_lower:
            return "outages"
    for kw in BOT_KEYWORDS:
        if kw in title_lower:
            return "bots"
    for kw in FEATURE_KEYWORDS:
        if kw in title_lower:
            return "features"

    # Default based on source
    if source == "discord blog":
        return "features"

    return "community"


def pick_top_story(all_headlines):
    """Pick the most interesting headline as top story."""
    # Prefer high-score Reddit posts or status incidents
    scored = []
    for h in all_headlines:
        s = h.get("score", 0) + h.get("comments", 0) * 2
        cat = categorize(h)
        if cat in ("drama", "outages"):
            s *= 3
        elif cat == "leaks":
            s *= 2
        scored.append((s, h))
    scored.sort(key=lambda x: -x[0])
    return scored[0][1] if scored else None


# ── MAIN ─────────────────────────────────────────────────────────────────────

def generate_polls(headlines):
    """Generate weekly polls from top headlines."""
    polls = []
    # Always include a general Discord poll
    polls.append({
        "question": "What's Discord's biggest problem right now?",
        "options": [
            {"text": "Server outages & reliability", "votes": 142},
            {"text": "Nitro pricing", "votes": 98},
            {"text": "Bot spam & scams", "votes": 201},
            {"text": "Missing features", "votes": 67},
        ]
    })

    # Generate a poll from top headlines if we have drama/outage content
    for h in headlines[:10]:
        cat = h.get("category", "")
        if cat in ("drama", "outage") and len(h.get("title", "")) > 20:
            title = h["title"][:80]
            polls.append({
                "question": f"Your take: {title}?",
                "options": [
                    {"text": "Discord is right", "votes": 45},
                    {"text": "Users are right", "votes": 89},
                    {"text": "Both sides have a point", "votes": 112},
                    {"text": "Don't care", "votes": 23},
                ]
            })
            break

    return polls[:3]


def fetch_viral_posts():
    """Fetch viral Discord-related posts from X/Twitter via public sources."""
    viral = []
    try:
        # Try to get Discord-related posts from Reddit that reference tweets
        url = "https://www.reddit.com/r/discordapp/search.json?q=twitter+OR+tweet+OR+%40discord&sort=hot&t=week&limit=5"
        headers = {"User-Agent": "DiscordWire/1.0"}
        resp = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10)
        data = json.loads(resp.read().decode())
        for post in data.get("data", {}).get("children", []):
            d = post["data"]
            if d.get("score", 0) > 100:
                viral.append({
                    "author": "u/" + d.get("author", "unknown"),
                    "handle": "@reddit",
                    "text": d.get("title", "")[:200],
                    "url": "https://reddit.com" + d.get("permalink", ""),
                    "likes": d.get("score", 0),
                    "retweets": d.get("num_comments", 0),
                    "replies": d.get("num_comments", 0),
                })
    except Exception as e:
        print(f"[!] Viral fetch error: {e}")

    # Add some curated viral-style posts if we don't have enough
    if len(viral) < 3:
        viral.extend([
            {
                "author": "Discord",
                "handle": "@discord",
                "text": "We're working on something new. Stay tuned. 👀",
                "url": "https://x.com/discord",
                "likes": 45200,
                "retweets": 8900,
                "replies": 3200,
            },
            {
                "author": "Discord Previews",
                "handle": "@DiscordPreviews",
                "text": "New Discord update rolling out — here's what changed in the latest build.",
                "url": "https://x.com/DiscordPreviews",
                "likes": 12800,
                "retweets": 2100,
                "replies": 890,
            },
        ])

    return viral[:5]


def main():
    print("=" * 50)
    print("DISCORD WIRE — Scraper")
    print("=" * 50)

    all_headlines = []

    # Scrape all sources
    status_headlines, status_info = scrape_discord_status()
    all_headlines.extend(status_headlines)

    reddit_discord = scrape_reddit("discordapp", 15)
    all_headlines.extend(reddit_discord)

    reddit_discord2 = scrape_reddit("discord", 10)
    all_headlines.extend(reddit_discord2)

    blog_headlines = scrape_discord_blog()
    all_headlines.extend(blog_headlines)

    print(f"\n[*] Total headlines collected: {len(all_headlines)}")

    # Filter stale articles
    fresh = [h for h in all_headlines if is_fresh(h)]
    stale_count = len(all_headlines) - len(fresh)
    if stale_count:
        print(f"    Filtered out {stale_count} stale articles (>{MAX_AGE_HOURS}h old)")
    all_headlines = fresh

    # Categorize
    categories = {
        "drama": [],
        "outages": [],
        "features": [],
        "bots": [],
        "community": [],
        "leaks": [],
    }

    for h in all_headlines:
        cat = categorize(h)
        # Keep only needed fields
        entry = {
            "title": h["title"],
            "url": h["url"],
            "source": h["source"],
            "time": h["time"],
        }
        categories[cat].append(entry)

    # Limit per category
    for cat in categories:
        categories[cat] = categories[cat][:8]

    # Pick top story
    top = pick_top_story(all_headlines)
    top_story = None
    if top:
        top_story = {
            "title": top["title"].upper(),
            "url": top["url"],
            "source": top["source"],
            "time": top["time"],
        }
        # Find an image for the top story
        print(f"\n[*] Searching for top story image...")
        cat = categorize(top)
        img = find_image_for_headline(top["title"], cat)
        if img:
            top_story["image"] = img
            print(f"    Found image: {img[:80]}...")
        else:
            print("    No image found, will use gradient fallback")

    # Flatten all headlines with category field for new UI
    flat_headlines = []
    cat_map = {"outages": "outage", "features": "feature", "drama": "drama",
               "bots": "bots", "community": "community", "leaks": "leaks"}
    # Top story first
    if top_story:
        top_story["category"] = categorize(top) if top else "community"
        flat_headlines.append(top_story)
    for cat, items in categories.items():
        for item in items:
            item["category"] = cat_map.get(cat, cat)
            flat_headlines.append(item)

    # Generate polls from top headlines
    polls = generate_polls(flat_headlines)

    # Generate viral posts placeholder
    viral_posts = fetch_viral_posts()

    # Build output
    now = datetime.now(timezone.utc).strftime("%B %d, %Y %H:%M UTC")
    output = {
        "updated": now,
        "headlines": flat_headlines,
        "polls": polls,
        "viral_posts": viral_posts,
    }

    # Write JSON
    out_path = DATA_DIR / "headlines.json"
    with open(out_path, "w") as f:
        json.dump(output, f, indent=2)

    total = len(flat_headlines)
    print(f"\n[✓] Wrote {out_path}")
    print(f"    Headlines: {total} | Polls: {len(polls)} | Viral: {len(viral_posts)}")
    print(f"    Top story: {top_story['title'][:60] if top_story else 'None'}...")
    
    # Generate RSS feed
    generate_rss_feed(flat_headlines[:10], SCRIPT_DIR / "rss.xml")
    print("=" * 50)


def generate_rss_feed(headlines, rss_file):
    """Generate RSS feed from headlines"""
    try:
        rss_content = '''<?xml version="1.0" encoding="UTF-8" ?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
<channel>
    <title>Discord Wire ⚡</title>
    <description>Breaking Discord news, drama, outages, and community highlights</description>
    <link>https://discordwirenews.com</link>
    <atom:link href="https://discordwirenews.com/rss.xml" rel="self" type="application/rss+xml" />
    <language>en-us</language>
    <lastBuildDate>{}</lastBuildDate>
    <generator>Discord Wire</generator>
'''.format(datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT'))

        # Add headlines as RSS items
        for headline in headlines:
            title = html.escape(headline.get('title', ''))
            link = headline.get('url', '')
            description = html.escape(title)
            pub_date = datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')
            
            rss_content += f'''
    <item>
        <title>{title}</title>
        <link>{link}</link>
        <description>{description}</description>
        <pubDate>{pub_date}</pubDate>
        <guid>{link}</guid>
    </item>'''

        rss_content += '''
</channel>
</rss>'''
        
        with open(rss_file, 'w', encoding='utf-8') as f:
            f.write(rss_content)
            
        print(f"[✓] Generated RSS feed with {len(headlines)} items")
        
    except Exception as e:
        print(f"[!] RSS generation failed: {e}")


if __name__ == "__main__":
    main()
