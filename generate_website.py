#!/usr/bin/env python3
"""
Generate static website from the Epic Games free games database.
Creates a complete static site with HTML, CSS, JS, and data files.
"""

import html
import json
import os
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timezone
from db_manager import DatabaseManager
from epic_client import resolve_tag_names


def slugify(text):
    """Convert game name to URL-friendly slug."""
    text = text.lower().strip()
    text = re.sub(r'[^\w\s-]', '', text)
    text = re.sub(r'[\s_]+', '-', text)
    text = re.sub(r'-+', '-', text)
    return text.strip('-')

_IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp')


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, '').strip().lower() in ('1', 'true', 'yes', 'on')

def ensure_directory(path):
    """Create directory if it doesn't exist"""
    os.makedirs(path, exist_ok=True)

OFFER_LABELS = {
    'BASE_GAME': 'Full game', 'DLC': 'DLC', 'ADD_ON': 'Add-on',
    'EDITION': 'Edition', 'BUNDLE': 'Bundle', 'OTHERS': 'Other offer',
}


def copy_images(db):
    """
    Incrementally sync game images to website directory.

    Performance: Only copies images referenced in the database (skips orphaned files).
    Only copies new/changed files instead of re-copying everything.
    """
    source = 'output/images'
    dest = 'website/images'

    if not os.path.exists(source):
        print("Warning: No images directory found")
        ensure_directory(dest)
        return

    ensure_directory(dest)

    # Only copy images that are referenced by games in the database
    with db.get_connection() as conn:
        cursor = conn.execute(
            "SELECT DISTINCT image_filename FROM games WHERE image_filename IS NOT NULL AND image_filename != ''"
        )
        needed_images = {row[0] for row in cursor.fetchall()}

    dest_files = set(os.listdir(dest)) if os.path.exists(dest) else set()
    copied = 0
    skipped = 0
    removed = 0

    missing_sources = []
    for filename in sorted(needed_images):
        if not filename.lower().endswith(_IMAGE_EXTENSIONS):
            continue
        source_path = os.path.join(source, filename)
        dest_path = os.path.join(dest, filename)
        try:
            source_stat = os.stat(source_path)
        except FileNotFoundError:
            missing_sources.append(filename)
            continue
        try:
            dest_stat = os.stat(dest_path)
        except FileNotFoundError:
            dest_stat = None
        if (dest_stat and source_stat.st_size == dest_stat.st_size
                and dest_stat.st_mtime_ns >= source_stat.st_mtime_ns):
            skipped += 1
            continue
        shutil.copy2(source_path, dest_path)
        copied += 1

    # Remove images from dest that are no longer needed
    for filename in dest_files:
        if filename.lower().endswith(_IMAGE_EXTENSIONS) and filename not in needed_images:
            dest_path = os.path.join(dest, filename)
            os.remove(dest_path)
            removed += 1

    print(f"Images sync: {copied} copied, {skipped} skipped, {removed} removed ({len(needed_images)} total)")

    if missing_sources:
        n = len(missing_sources)
        preview = missing_sources[:15]
        suffix = f" (+{n - len(preview)} more)" if n > len(preview) else ""
        print(
            f"⚠️  {n} image file(s) referenced in the database are missing under {source!r}: "
            f"{', '.join(preview)}{suffix}",
            file=sys.stderr,
        )
        in_ci = os.environ.get('CI') == 'true'
        force_fail = _env_truthy('GENERATE_WEBSITE_FAIL_ON_MISSING_IMAGES')
        allow_missing = _env_truthy('GENERATE_WEBSITE_ALLOW_MISSING_IMAGES')
        if force_fail or (in_ci and not allow_missing):
            print(
                "Error: Refusing to publish with missing images. "
                "Restore files under output/images, or re-run the scraper. "
                "To override in CI only if you accept broken thumbnails: "
                "set GENERATE_WEBSITE_ALLOW_MISSING_IMAGES=1.",
                file=sys.stderr,
            )
            raise SystemExit(1)

def export_data_json(db):
    """Export database data to JSON for website consumption"""
    print("Exporting data from database...")

    # Get statistics
    stats = db.get_statistics()
    games_by_year = db.get_games_by_year()

    # Get games
    current_games_pc = db.get_current_games()
    upcoming_games_pc = db.get_upcoming_games()
    all_games_pc = db.get_all_games_chronological()

    # Get promotion counts per game for recurring detection
    promo_counts = {}
    with db.get_connection() as conn:
        for row in conn.execute("SELECT game_id, COUNT(*) as cnt FROM promotions GROUP BY game_id"):
            promo_counts[row['game_id']] = row['cnt']

    # Format games for JSON export
    def format_game(game):
        original_price = None
        currency = None
        if game.get('original_price_cents') is not None and game.get('original_price_cents') > 0:
            original_price = game['original_price_cents'] / 100.0
            currency = game.get('currency_code', 'USD')

        # Compute free duration in hours
        duration_hours = None
        if game.get('start_date') and game.get('end_date'):
            try:
                from datetime import datetime as dt
                s = dt.fromisoformat(str(game['start_date']).replace('Z', '+00:00'))
                e = dt.fromisoformat(str(game['end_date']).replace('Z', '+00:00'))
                duration_hours = round((e - s).total_seconds() / 3600, 1)
            except (ValueError, TypeError):
                pass

        free_count = promo_counts.get(game['id'], 1)

        epic_id = game['epic_id']
        detail_slug = f'{slugify(game["name"])}-{epic_id[:8]}'

        return {
            'id': game['id'],
            'epicId': epic_id,
            'detailSlug': detail_slug,
            'name': game['name'],
            'link': game['link'],
            'rating': game['epic_rating'],
            'image': f"images/{game['image_filename']}" if game['image_filename'] else None,
            'originalPrice': original_price,
            'discountPrice': (game.get('discount_price_cents') / 100.0) if game.get('discount_price_cents') else None,
            'currency': currency,
            'description': game.get('description'),
            'sellerName': game.get('seller_name'),
            'sellerId': game.get('seller_id'),
            'offerType': game.get('offer_type'),
            'offerLabel': OFFER_LABELS.get(game.get('offer_type'), 'Unclassified offer'),
            'listingStatus': game.get('listing_status'),
            'isCodeRedemptionOnly': bool(game.get('is_code_redemption_only')),
            'isBlockchainUsed': bool(game.get('is_blockchain_used')),
            'effectiveDate': game.get('effective_date'),
            'viewableDate': game.get('viewable_date'),
            'expiryDate': game.get('expiry_date'),
            'tagIds': game.get('tag_ids'),
            'tagNames': resolve_tag_names(game.get('tag_ids')),
            'categories': game.get('categories'),
            'firstFreeDate': game.get('first_free_date'),
            'lastFreeDate': game.get('last_free_date'),
            'startDate': game.get('start_date'),
            'endDate': game.get('end_date'),
            'freeDurationHours': duration_hours,
            'freeCount': free_count,
            'status': game.get('all_statuses', '').split(',')[0] if game.get('all_statuses') else None,
        }

    # Format price statistics
    total_value = stats.get('total_value_cents')
    avg_price = stats.get('avg_price_cents')
    current_year_value = stats.get('current_year_value_cents')
    
    # Convert cents to currency units for display
    # Check what currency most games use (default to GBP for UK)
    total_value_display = total_value / 100.0 if total_value else None
    avg_price_display = avg_price / 100.0 if avg_price else None
    current_year_value_display = current_year_value / 100.0 if current_year_value else None
    
    # Determine currency from current games data
    currency_code = 'GBP'
    for g in current_games_pc:
        gc = g.get('currency_code')
        if gc:
            currency_code = gc
            break

    # Get seller stats
    seller_stats = []
    try:
        raw_sellers = db.get_seller_stats(20)
        for s in raw_sellers:
            if s.get('seller_name'):
                seller_stats.append({
                    'name': s['seller_name'],
                    'gameCount': s['game_count'],
                    'totalValue': (s.get('total_value_cents') or 0) / 100.0,
                })
    except Exception:
        pass

    daily_events = load_daily_giveaway_events(db)

    # Create main data export
    data_export = {
        'lastUpdated': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'sellerStats': seller_stats,
        'dailyGiveawayEvents': daily_events,
        'statistics': {
            'totalGames': stats.get('total_games', 0),
            'totalPromotions': stats.get('total_promotions', 0),
            'firstGameDate': stats.get('first_game_date'),
            'avgGamesPerWeek': stats.get('avg_games_per_week', 0),
            'gamesByYear': games_by_year,
            'totalValue': total_value_display,
            'avgPrice': avg_price_display,
            'currentYearValue': current_year_value_display,
            'currency': currency_code,
        },
        'currentGames': [format_game(g) for g in current_games_pc],
        'upcomingGames': [format_game(g) for g in upcoming_games_pc],
        'allGames': [format_game(g) for g in all_games_pc],
    }

    # Save main data file (atomic write: temp file then rename)
    data_file = 'website/data/games.json'
    ensure_directory('website/data')
    tmp = data_file + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data_export, f, separators=(',', ':'), ensure_ascii=False)
        os.replace(tmp, data_file)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise

    fields = ("id", "detailSlug", "name", "link", "rating", "image",
              "originalPrice", "currency", "offerType", "offerLabel", "firstFreeDate", "sellerName")
    browser_data = {
        **data_export,
        "allGames": [{key: game[key] for key in fields} for game in data_export["allGames"]],
    }
    browser_file = 'website/data/browse.json'
    with open(browser_file + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(browser_data, f, separators=(',', ':'), ensure_ascii=False)
    os.replace(browser_file + '.tmp', browser_file)

    print(f"Exported {len(all_games_pc)} PC games to {data_file}")
    return data_export

def format_price(amount, currency='GBP'):
    """Format price amount with currency symbol"""
    if amount is None or amount == 0:
        return '£0'
    
    # Format with currency symbol
    if currency == 'GBP':
        return f'£{amount:,.0f}'
    elif currency == 'USD':
        return f'${amount:,.0f}'
    else:
        return f'{amount:,.0f} {currency}'

def holiday_event_banner(games, now=None):
    """Render seasonal flair only when the catalog supplies evidence."""
    from datetime import timedelta

    now = now or datetime.now(timezone.utc)
    if not (now.month == 12 or (now.month == 1 and now.day <= 7)):
        return ""
    daily = announced = False
    for game in games:
        try:
            start = datetime.fromisoformat(game["startDate"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(game["endDate"].replace("Z", "+00:00"))
            if end <= now or start > now + timedelta(days=7):
                continue
            title = game["name"].casefold()
            announced |= "mystery game" in title and "holiday" in title
            daily |= start <= now and end - start == timedelta(hours=24)
        except (KeyError, ValueError, TypeError, AttributeError):
            continue
    if not (announced or daily):
        return ""
    message = (
        "A 24-hour giveaway is live. Check the countdown below."
        if daily else "A holiday mystery giveaway has been announced. See upcoming offers."
    )
    return (
        '<aside class="holiday-event" aria-label="Epic holiday giveaways">'
        '<strong>&#10052; Epic Holiday Giveaways</strong>'
        f'<p>{message}</p></aside>'
    )


def _parse_event_dt(value):
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_event_day(dt):
    return f"{dt.day} {dt.strftime('%b')}"


def _format_event_range(start, end):
    if start.date() == end.date():
        return f"{_format_event_day(start)} {start.year}"
    if start.year == end.year:
        return f"{_format_event_day(start)} - {_format_event_day(end)} {start.year}"
    return f"{_format_event_day(start)} {start.year} - {_format_event_day(end)} {end.year}"


def _holiday_season_year(start):
    if start.month == 12:
        return start.year
    if start.month == 1 and start.day <= 10:
        return start.year - 1
    if start.month == 11 and start.day >= 15:
        return start.year
    return None


def _event_status(start, end, now):
    if start <= now <= end:
        return "live"
    if now < start:
        return "upcoming"
    return "past"


def _themed_event_meta(start):
    if start.month == 5 and start.day == 4:
        return {
            "theme": "starwars",
            "kicker": "May the 4th",
            "title": "May the 4th",
            "subtitle": "Star Wars Day 24-hour giveaway",
        }
    if start.month == 8 and start.day == 13:
        return {
            "theme": "launch",
            "kicker": "Launch day",
            "title": "Launch Day Giveaway",
            "subtitle": "Free for 24 hours on release day",
        }
    if start.month == 9 and start.day == 28:
        return {
            "theme": "surprise",
            "kicker": "Special event",
            "title": "Surprise 24-Hour Giveaway",
            "subtitle": "One day only",
        }
    return {
        "theme": "surprise",
        "kicker": "Special event",
        "title": "24-Hour Giveaway",
        "subtitle": "One day only",
    }


def group_daily_giveaway_events(rows, now=None):
    """Group 24-hour promotions into Christmas game-a-day runs and themed one-day events."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    else:
        now = now.astimezone(timezone.utc)

    parsed = []
    for row in rows:
        try:
            start = _parse_event_dt(row["start_date"])
            end = _parse_event_dt(row["end_date"])
        except (KeyError, TypeError, ValueError):
            continue
        hours = (end - start).total_seconds() / 3600
        if not (23 <= hours <= 25):
            continue
        parsed.append((start, end, row))

    holiday_groups = defaultdict(list)
    themed_groups = defaultdict(list)
    for start, end, row in parsed:
        season = _holiday_season_year(start)
        if season is not None:
            holiday_groups[season].append((start, end, row))
        else:
            themed_groups[start.date()].append((start, end, row))

    def make_game(start, end, row):
        epic_id = row.get("epic_id") or ""
        name = row.get("name") or "Unknown game"
        image_filename = row.get("image_filename")
        return {
            "id": row.get("id"),
            "epicId": epic_id,
            "name": name,
            "image": f"images/{image_filename}" if image_filename else None,
            "detailSlug": f"{slugify(name)}-{epic_id[:8]}",
            "link": row.get("link"),
            "startDate": start.isoformat().replace("+00:00", "Z"),
            "endDate": end.isoformat().replace("+00:00", "Z"),
            "dateLabel": _format_event_day(start),
            "status": _event_status(start, end, now),
        }

    events = []
    for season, group in holiday_groups.items():
        distinct_days = {start.date() for start, _, _ in group}
        if len(distinct_days) < 3:
            continue
        group.sort(key=lambda item: (item[0], (item[2].get("name") or "").lower()))
        start = min(item[0] for item in group)
        end = max(item[1] for item in group)
        events.append({
            "id": f"holiday-{season}",
            "kind": "holiday",
            "theme": "christmas",
            "kicker": "Christmas game-a-day",
            "title": f"Holiday Sale {season}",
            "subtitle": "A new game every day for Christmas",
            "dateRange": _format_event_range(start, end),
            "startDate": start.isoformat().replace("+00:00", "Z"),
            "endDate": end.isoformat().replace("+00:00", "Z"),
            "status": _event_status(start, end, now),
            "dayCount": len(distinct_days),
            "gameCount": len(group),
            "games": [make_game(s, e, r) for s, e, r in group],
        })

    for day, group in themed_groups.items():
        group.sort(key=lambda item: (item[0], (item[2].get("name") or "").lower()))
        start = min(item[0] for item in group)
        end = max(item[1] for item in group)
        meta = _themed_event_meta(start)
        events.append({
            "id": f"event-{day.isoformat()}",
            "kind": "themed",
            **meta,
            "dateRange": _format_event_range(start, end),
            "startDate": start.isoformat().replace("+00:00", "Z"),
            "endDate": end.isoformat().replace("+00:00", "Z"),
            "status": _event_status(start, end, now),
            "dayCount": 1,
            "gameCount": len(group),
            "games": [make_game(s, e, r) for s, e, r in group],
        })

    status_order = {"live": 0, "upcoming": 1, "past": 2}
    events.sort(key=lambda event: (
        status_order.get(event["status"], 3),
        -_parse_event_dt(event["startDate"]).timestamp(),
    ))
    return events


def load_daily_giveaway_events(db, now=None):
    with db.get_connection() as conn:
        rows = conn.execute("""
            SELECT g.id, g.epic_id, g.name, g.image_filename, g.link,
                   p.start_date, p.end_date
            FROM games g
            JOIN promotions p ON p.game_id = g.id
            WHERE g.platform = 'PC'
              AND ABS((julianday(p.end_date) - julianday(p.start_date)) * 24 - 24) <= 1.5
            ORDER BY p.start_date ASC, g.name ASC
        """).fetchall()
    return group_daily_giveaway_events([dict(row) for row in rows], now=now)


def _event_icon(theme):
    if theme == "christmas":
        return (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
            'stroke-linecap="round" aria-hidden="true">'
            '<path d="M12 2v20M4.2 6.5l15.6 11M19.8 6.5L4.2 17.5M12 5l-2-2M12 5l2-2M12 19l-2 2M12 19l2 2'
            'M5.5 10l-2.6-.7M5.5 14l-2.6.7M18.5 10l2.6-.7M18.5 14l2.6.7"/></svg>'
        )
    if theme == "starwars":
        return (
            '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">'
            '<path d="M12 2l2.9 6.26 6.85.63-5.17 4.6 1.52 6.71L12 16.77 5.9 20.2l1.52-6.71L2.25 8.89l6.85-.63L12 2z"/></svg>'
        )
    if theme == "launch":
        return (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M4.5 16.5c-1.5 1.26-2 5-2 5s3.74-.5 5-2c.71-.84.7-2.13-.09-2.91a2.18 2.18 0 0 0-2.91-.09z"/>'
            '<path d="M12 15l-3-3a22 22 0 0 1 2-3.95A12.88 12.88 0 0 1 22 2c0 2.72-.78 7.5-6 11a22.35 22.35 0 0 1-4 2z"/>'
            '<path d="M9 12H4s.55-3.03 2-4c1.62-1.08 5 0 5 0M12 15v5s3.03-.55 4-2c1.08-1.62 0-5 0-5"/></svg>'
        )
    return (
        '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">'
        '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"/>'
        '<path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/></svg>'
    )


def _render_event_game(game):
    name = html.escape(game["name"])
    href = f"game/{html.escape(game['detailSlug'])}.html"
    if game.get("image"):
        image = (
            f'<img src="{html.escape(game["image"])}" alt="{name}" loading="lazy">'
        )
    else:
        image = '<div class="event-game-placeholder">No image</div>'
    badge = ""
    if game.get("status") == "live":
        badge = '<span class="event-game-badge event-game-badge--live">Live</span>'
    elif game.get("status") == "upcoming":
        badge = '<span class="event-game-badge event-game-badge--soon">Soon</span>'
    return (
        f'<a class="event-game" href="{href}" title="{name}" role="listitem">'
        f'<div class="event-game-art">{image}{badge}</div>'
        f'<div class="event-game-name">{name}</div>'
        f'<div class="event-game-date">{html.escape(game["dateLabel"])}</div>'
        f'</a>'
    )


def _render_event_card(event, featured=False):
    theme = html.escape(event["theme"])
    icon = _event_icon(event["theme"])
    title = html.escape(event["title"])
    subtitle = html.escape(event["subtitle"])
    kicker = html.escape(event["kicker"])
    date_range = html.escape(event["dateRange"])
    game_count = event["gameCount"]
    game_word = "game" if game_count == 1 else "games"
    pills = [f'<span class="event-pill">{game_count} {game_word}</span>']
    if event.get("kind") == "holiday" and event.get("dayCount", 0) > 1:
        day_word = "day" if event["dayCount"] == 1 else "days"
        pills.insert(0, f'<span class="event-pill">{event["dayCount"]} {day_word}</span>')
    if event.get("status") == "live":
        pills.insert(0, '<span class="event-pill event-pill--live">Live now</span>')
    elif event.get("status") == "upcoming":
        pills.insert(0, '<span class="event-pill event-pill--upcoming">Upcoming</span>')
    games_html = "\n".join(_render_event_game(game) for game in event["games"])
    featured_class = " event-card--featured" if featured else ""
    return f"""
        <article class="event-card event-card--{theme}{featured_class}">
            <div class="event-card-decor" aria-hidden="true">{icon}</div>
            <header class="event-head">
                <div class="event-heading">
                    <span class="event-kicker">{kicker}</span>
                    <div class="event-title-row">
                        <span class="event-icon" aria-hidden="true">{icon}</span>
                        <h3 class="event-title">{title}</h3>
                    </div>
                    <p class="event-subtitle">{subtitle} <span class="event-dot">&middot;</span> {date_range}</p>
                </div>
                <div class="event-pills">{''.join(pills)}</div>
            </header>
            <div class="event-games" role="list" aria-label="{title} games">
                {games_html}
            </div>
        </article>"""


def generate_daily_events_html(events):
    if not events:
        return ""
    featured = None
    rest = list(events)
    if rest and rest[0].get("status") in ("live", "upcoming"):
        featured = rest.pop(0)
    holiday_count = sum(1 for event in events if event.get("kind") == "holiday")
    themed_count = sum(1 for event in events if event.get("kind") == "themed")
    total_games = sum(event.get("gameCount", 0) for event in events)
    summary_parts = []
    if holiday_count:
        word = "event" if holiday_count == 1 else "events"
        summary_parts.append(f"{holiday_count} Christmas {word}")
    if themed_count:
        word = "event" if themed_count == 1 else "events"
        summary_parts.append(f"{themed_count} themed {word}")
    word = "game" if total_games == 1 else "games"
    summary_parts.append(f"{total_games} daily {word}")
    summary = "".join(
        f'<span class="events-summary-chip">{html.escape(part)}</span>' for part in summary_parts
    )
    featured_html = (
        f'<div class="events-featured">{_render_event_card(featured, featured=True)}</div>'
        if featured else ""
    )
    grid_html = (
        '<div class="events-grid">' + "".join(_render_event_card(event) for event in rest) + "</div>"
        if rest else ""
    )
    return f"""
    <!-- Game-a-Day Events Section -->
    <section class="events-section" id="game-a-day-events">
        <div class="container">
            <div class="events-header">
                <span class="events-eyebrow">Seasonal and special events</span>
                <h2>Game-a-Day Events</h2>
                <p>Every game from Epic's Christmas daily giveaways and other themed 24-hour events.</p>
                <div class="events-summary">{summary}</div>
            </div>
            {featured_html}
            {grid_html}
        </div>
    </section>
"""


def generate_html(data):
    """Generate index.html from template"""
    print("Generating HTML...")

    current_games = data['currentGames']
    stats = data['statistics']
    currency = stats.get('currency', 'GBP')
    current_year_value = stats.get('currentYearValue', 0)

    # Build conditional current year value stat card
    current_year = datetime.now(timezone.utc).strftime('%Y')
    current_year_stat = ''
    if current_year_value:
        current_year_stat = f'''<div class="stat-card">
                    <div class="stat-number">{format_price(current_year_value, currency)}</div>
                    <div class="stat-label">{current_year} Value</div>
                </div>'''

    # Build OG image tags from first current game image
    og_image_tags = ''
    if current_games and current_games[0].get('image'):
        og_img = current_games[0]['image']
        og_image_tags = f'''
    <meta property="og:image" content="https://evenwebb.github.io/epic-free-games-scraper/{og_img}">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta name="twitter:image" content="https://evenwebb.github.io/epic-free-games-scraper/{og_img}">'''

    # JSON-LD: WebSite with SearchAction (double braces for f-string nesting in html)
    site_jsonld = '''    <script type="application/ld+json">
    { "@context": "https://schema.org", "@type": "WebSite", "name": "Epic Games Free Games Tracker", "url": "https://evenwebb.github.io/epic-free-games-scraper/", "description": "Complete archive of ''' + str(stats['totalGames']) + '''+ free games from Epic Games Store since 2018.", "potentialAction": { "@type": "SearchAction", "target": { "@type": "EntryPoint", "urlTemplate": "https://evenwebb.github.io/epic-free-games-scraper/#search={search_term_string}" }, "query-input": "required name=search_term_string" } }
    </script>'''

    # JSON-LD: ItemList for current free games
    current_games_jsonld = ''
    if current_games:
        items_parts = []
        for i, g in enumerate(current_games, 1):
            g_name = g['name'].replace('"', '\\"')
            g_link = g['link']
            g_img = g.get('image', '')
            g_curr = g.get('currency', 'GBP')
            items_parts.append(f'''        {{
            "@type": "ListItem",
            "position": "{i}",
            "item": {{
                "@type": "VideoGame",
                "name": "{g_name}",
                "url": "{g_link}",
                "image": "https://evenwebb.github.io/epic-free-games-scraper/{g_img}",
                "offers": {{
                    "@type": "Offer",
                    "price": "0",
                    "priceCurrency": "{g_curr}"
                }}
            }}
        }}''')
        current_games_jsonld = f'''    <script type="application/ld+json">
    {{
        "@context": "https://schema.org",
        "@type": "ItemList",
        "name": "Current Free Games on Epic Games Store",
        "numberOfItems": "{len(current_games)}",
        "itemListElement": [
{",".join(items_parts)}
        ]
    }}
    </script>'''

    # Build head extras string (non-f-string to preserve JSON-LD braces)
    head_extras = (
        '    <meta name="keywords" content="Epic Games, free games, PC games, free PC games, game tracker, free game history">\n'
        '    <meta name="robots" content="index, follow">\n'
        '    <link rel="canonical" href="https://evenwebb.github.io/epic-free-games-scraper/">'
        + og_image_tags +
        '\n    <link rel="icon" type="image/svg+xml" href="/epic-free-games-scraper/favicon.svg">\n'
        + site_jsonld + '\n'
        + current_games_jsonld
    )

    html = f'''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Epic Games Free Games History - Tracking {stats['totalGames']}+ Free Games Since 2018</title>
    <meta name="description" content="Complete history of free PC games given away by Epic Games Store. Track {stats['totalGames']}+ free games given away since 2018.">
    <meta property="og:title" content="Epic Games Free Games History">
    <meta property="og:description" content="Complete archive of {stats['totalGames']}+ free games from Epic Games Store since 2018. Browse the full history of every free game.">
    <meta property="og:type" content="website">
    <meta property="og:url" content="https://evenwebb.github.io/epic-free-games-scraper/">
    <meta property="og:site_name" content="Epic Games Free Games Tracker">
    <meta property="og:locale" content="en_GB">
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="Epic Games Free Games History">
    <meta name="twitter:description" content="Complete archive of {stats['totalGames']}+ free games from Epic Games Store.">
    <link rel="manifest" href="/epic-free-games-scraper/manifest.json">
    <link rel="alternate" type="application/rss+xml" title="Epic Games Free Games RSS" href="/epic-free-games-scraper/feed.xml">
    <link rel="alternate" type="application/atom+xml" title="Epic Games Free Games Atom" href="/epic-free-games-scraper/feed.xml">
    <link rel="stylesheet" href="css/styles.css">
    <link rel="stylesheet" href="css/timeline.css">
{head_extras}
</head>
<body>
    <!-- GitHub Corner Badge -->
    <a href="https://github.com/evenwebb/epic-free-games-scraper" class="github-corner" aria-label="View source on GitHub" target="_blank" rel="noopener">
        <svg width="80" height="80" viewBox="0 0 250 250" style="fill:#0078f2; color:#fff; position: fixed; top: 0; border: 0; right: 0; z-index: 1000;" aria-hidden="true">
            <path d="M0,0 L115,115 L130,115 L142,142 L250,250 L250,0 Z"></path>
            <path d="M128.3,109.0 C113.8,99.7 119.0,89.6 119.0,89.6 C122.0,82.7 120.5,78.6 120.5,78.6 C119.2,72.0 123.4,76.3 123.4,76.3 C127.3,80.9 125.5,87.3 125.5,87.3 C122.9,97.6 130.6,101.9 134.4,103.2" fill="currentColor" style="transform-origin: 130px 106px;" class="octo-arm"></path>
            <path d="M115.0,115.0 C114.9,115.1 118.7,116.5 119.8,115.4 L133.7,101.6 C136.9,99.2 139.9,98.4 142.2,98.6 C133.8,88.0 127.5,74.4 143.8,58.0 C148.5,53.4 154.0,51.2 159.7,51.0 C160.3,49.4 163.2,43.6 171.4,40.1 C171.4,40.1 176.1,42.5 178.8,56.2 C183.1,58.6 187.2,61.8 190.9,65.4 C194.5,69.0 197.7,73.2 200.1,77.6 C213.8,80.2 216.3,84.9 216.3,84.9 C212.7,93.1 206.9,96.0 205.4,96.6 C205.1,102.4 203.0,107.8 198.3,112.5 C181.9,128.9 168.3,122.5 157.7,114.1 C157.9,116.9 156.7,120.9 152.7,124.9 L141.0,136.5 C139.8,137.7 141.6,141.9 141.8,141.8 Z" fill="currentColor" class="octo-body"></path>
        </svg>
    </a>
    <style>.github-corner:hover .octo-arm{{animation:octocat-wave 560ms ease-in-out}}@keyframes octocat-wave{{0%,100%{{transform:rotate(0)}}20%,60%{{transform:rotate(-25deg)}}40%,80%{{transform:rotate(10deg)}}}}@media (max-width:500px){{.github-corner:hover .octo-arm{{animation:none}}.github-corner .octo-arm{{animation:octocat-wave 560ms ease-in-out}}}}</style>

    <header class="site-header">
        <div class="container">
            <h1>Epic Games Free Games History</h1>
            <p class="subtitle">Complete archive of free PC games since 2018</p>
            <p class="last-updated">Last updated: {datetime.now(timezone.utc).strftime('%B %d, %Y at %H:%M UTC')}</p>
            <button id="themeToggle" class="theme-toggle" aria-label="Toggle dark/light mode" title="Toggle theme">&#9788;</button>
        </div>
    </header>

    <style>
        .holiday-event {{ max-width: 64rem; margin: 1.5rem auto; padding: 1rem;
            text-align: center; border: 1px solid #60c6bf; border-radius: .75rem;
            color: #f5fbff; background: #123d46; }}
        .holiday-event p {{ margin: .25rem 0 0; }}
    </style>
    {holiday_event_banner([*current_games, *data.get("upcomingGames", [])])}

    <!-- Current Free Games Hero Section -->
    <section class="hero-section" id="current-games">
        <div class="container">
            <h2>Free Right Now! 🎮</h2>
            <div class="current-games-grid">
                {generate_current_games_html(current_games)}
            </div>
        </div>
    </section>

    {generate_daily_events_html(data.get('dailyGiveawayEvents', []))}

    <!-- Statistics Dashboard -->
    <section class="stats-section" id="statistics">
        <div class="container">
            <h2>Statistics</h2>
            <div class="stats-grid">
                <div class="stat-card">
                    <div class="stat-number">{stats['totalGames']}</div>
                    <div class="stat-label">Total Games</div>
                </div>
                <div class="stat-card">
                    <div class="stat-number">{len(data['currentGames'])}</div>
                    <div class="stat-label">Free Now</div>
                </div>
                <div class="stat-card">
                    <div class="stat-number">{stats['totalPromotions']}</div>
                    <div class="stat-label">Total Promotions</div>
                </div>
                <div class="stat-card">
                    <div class="stat-number">{stats['avgGamesPerWeek']:.1f}</div>
                    <div class="stat-label">Games/Week</div>
                </div>
                {current_year_stat}
            </div>
            <div class="chart-container">
                <canvas id="gamesChart"></canvas>
            </div>
        </div>
    </section>

    <!-- Search and Filter Controls -->
    <section class="search-section" id="search">
        <div class="container">
            <div class="search-controls">
                <input type="search" id="gameSearch" placeholder="Search games..." class="search-input">
                <select id="offerTypeFilter" class="filter-select">
                    <option value="all">All Types</option>
                    <option value="BASE_GAME">Full Games</option>
                    <option value="ADD_ON">Add-ons</option>
                    <option value="DLC">DLC</option>
                    <option value="EDITION">Editions</option>
                    <option value="BUNDLE">Bundles</option>
                    <option value="unknown">Other and unclassified</option>
                </select>
                <select id="yearFilter" class="filter-select">
                    <option value="all">All Years</option>
                    {generate_year_options(stats['gamesByYear'])}
                </select>
                <select id="sortOrder" class="filter-select">
                    <option value="newest">Newest First</option>
                    <option value="oldest">Oldest First</option>
                    <option value="alpha">A-Z</option>
                    <option value="rating">Highest Rated</option>
                </select>
            </div>
        </div>
    </section>

    <!-- Upcoming Free Games -->
    <section class="upcoming-section" id="upcoming-games">
        <div class="container">
            <h2>Coming Soon - Next Free Games</h2>
            <div id="upcomingGamesGrid" class="upcoming-games-grid">
                <!-- Upcoming games will be populated by JavaScript -->
            </div>
        </div>
    </section>

    <!-- Timeline View -->
    <section class="timeline-section" id="timeline">
        <div class="container">
            <h2>Complete History</h2>
            <div id="gameTimeline" class="timeline">
                <!-- Timeline will be populated by JavaScript -->
            </div>
            <div id="loadingMessage" class="loading">Loading games...</div>
            <div id="noResults" class="no-results" style="display: none;">No games found matching your filters.</div>
        </div>
    </section>

    <footer class="site-footer">
        <div class="container">
            <div class="footer-content">
                <div class="footer-section">
                    <h3>About</h3>
                    <p>Data sourced from Epic Games Store API. Not affiliated with Epic Games.</p>
                    <p>This is a fan-made archive to track the history of free games.</p>
                </div>
                <div class="footer-section">
                    <h3>Open Source</h3>
                    <p>
                        <a href="https://github.com/evenwebb/epic-free-games-scraper" target="_blank" rel="noopener">
                            <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" style="vertical-align: middle; margin-right: 4px;">
                                <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.013 8.013 0 0016 8c0-4.42-3.58-8-8-8z"></path>
                            </svg>
                            View on GitHub
                        </a>
                    </p>
                    <p>
                        <a href="https://github.com/evenwebb" target="_blank" rel="noopener">
                            Created by evenwebb
                        </a>
                    </p>
                </div>
                <div class="footer-section">
                    <h3>Stats</h3>
                    <p>{stats['totalGames']} games tracked</p>
                    <p>Since {stats.get('firstGameDate', '2018')[:4]}</p>
                    <p>Updated daily at 4pm UK time</p>
                </div>
            </div>
            <div class="footer-bottom">
                <p>&copy; {datetime.now(timezone.utc).strftime('%Y')} Epic Free Games Tracker. GPL-3.0 License.</p>
            </div>
        </div>
    </footer>

    <!-- Back to Top Button -->
    <button id="backToTop" class="back-to-top" aria-label="Back to top">
        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <polyline points="18 15 12 9 6 15"></polyline>
        </svg>
    </button>

    <!-- Load Chart.js for statistics visualization -->
    <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>

    <!-- Load our JavaScript -->
    <script src="js/app.js"></script>
    <script src="js/upcoming.js"></script>
    <script src="js/timeline.js"></script>
    <script src="js/stats.js"></script>
    <script src="js/search.js"></script>

    <!-- Theme toggle, PWA, countdown init -->
    <script>
        // Dark/light mode toggle
        (function() {{
            const saved = localStorage.getItem('theme');
            const btn = document.getElementById('themeToggle');
            if (saved === 'light') {{
                document.body.classList.add('light-mode');
                if (btn) btn.innerHTML = '&#9790;';
            }} else if (saved === 'dark') {{
                document.body.classList.add('dark-mode');
            }}
            if (btn) {{
                btn.addEventListener('click', () => {{
                    const isLight = document.body.classList.toggle('light-mode');
                    document.body.classList.remove('dark-mode');
                    localStorage.setItem('theme', isLight ? 'light' : 'dark');
                    btn.innerHTML = isLight ? '&#9790;' : '&#9788;';
                }});
            }}
        }})();

        // PWA service worker
        if ('serviceWorker' in navigator) {{
            navigator.serviceWorker.register('/epic-free-games-scraper/sw.js');
        }}

        // Back to Top
        const backToTopButton = document.getElementById('backToTop');
        window.addEventListener('scroll', () => {{
            if (window.pageYOffset > 300) {{
                backToTopButton.classList.add('visible');
            }} else {{
                backToTopButton.classList.remove('visible');
            }}
        }});
        backToTopButton.addEventListener('click', () => {{
            window.scrollTo({{ top: 0, behavior: 'smooth' }});
        }});
    </script>
</body>
</html>
'''

    # Write HTML file (atomic write)
    html_path = 'website/index.html'
    tmp = html_path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(html)
        os.replace(tmp, html_path)
    except OSError:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise

    print("Generated index.html")

def escape(s):
    """Escape HTML to prevent XSS."""
    return html.escape(str(s)) if s is not None else ''

def generate_current_games_html(games):
    """Generate HTML for current free games cards"""
    if not games:
        return '<p class="no-games">No free games available right now.</p>'

    html_parts = []
    for game in games:
        name = escape(game["name"])
        img_src = escape(game["image"]) if game.get('image') else ''
        detail_slug = game.get('detailSlug')
        detail_url = f'game/{escape(detail_slug)}.html' if detail_slug else None

        # Image with optional detail page link
        if game.get('image'):
            img_tag = f'<img src="{img_src}" alt="{name}" loading="lazy">'
            image_html = f'<a href="{detail_url}">{img_tag}</a>' if detail_url else img_tag
        else:
            image_html = '<div class="no-image">No Image</div>'

        # Title with optional detail page link
        if detail_url:
            title_html = f'<h3><a href="{detail_url}">{name}</a></h3>'
        else:
            title_html = f'<h3>{name}</h3>'

        price_html = ''
        if game.get('originalPrice') and game.get('originalPrice') > 0:
            currency = game.get('currency', 'GBP')
            price_html = f'<div class="game-price">Value: {format_price(game["originalPrice"], currency)}</div>'

        start_date_html = ''
        if game.get('startDate'):
            try:
                start_date = datetime.fromisoformat(game['startDate'].replace('Z', '+00:00'))
                start_date_html = f'<div class="game-start-date">Available since: {start_date.strftime("%B %d, %Y")}</div>'
            except (ValueError, TypeError, OSError):
                pass

        seller_html = ''
        seller = game.get('sellerName')
        if seller:
            seller_html = f'<div class="game-seller">{escape(seller)}</div>'

        duration_badge = ''
        dur = game.get('freeDurationHours')
        if dur:
            days = int(dur / 24)
            label = f'{days} days' if days > 1 and dur % 24 == 0 else f'{dur:g} hours'
            duration_badge = f'<span class="badge badge-duration">Free for {label}</span>'

        recurring_badge = ''
        fc = game.get('freeCount', 1)
        if fc > 1:
            recurring_badge = f'<span class="badge badge-recurring">Previously free {fc - 1}x</span>'

        desc = game.get('description')
        desc_html = f'<p class="game-desc">{escape(desc)}</p>' if desc else ''

        # Store link
        store_link = ''
        if detail_url:
            store_link = f'<a href="{escape(game["link"])}" target="_blank" rel="noopener" class="hero-card-store-link">Epic Store &#x2197;</a>'

        html_parts.append(f'''
            <div class="hero-card">
                <div class="hero-card-image">
                    {image_html}
                </div>
                <div class="hero-card-content">
                    {title_html}
                    <span class="offer-chip">{escape(game.get('offerLabel', 'Unclassified offer'))}</span>
                    {seller_html}
                    {start_date_html}
                    {price_html}
                    {duration_badge} {recurring_badge}
                    {desc_html}
                    <div class="countdown" data-end="{game.get("endDate", "")}">Time remaining...</div>
                    <a href="{escape(game["link"])}" target="_blank" rel="noopener" class="cta-button">Get It Free</a>
                    {store_link}
                </div>
            </div>
        ''')

    return '\n'.join(html_parts)

def generate_year_options(games_by_year):
    """Generate year filter options"""
    years = sorted(games_by_year.keys(), reverse=True)
    return '\n'.join([f'<option value="{year}">{year}</option>' for year in years])

def generate_manifest():
    """Generate PWA manifest.json."""
    manifest = {
        'name': 'Epic Games Free Games Tracker',
        'short_name': 'Epic Free Games',
        'description': 'Complete history of free games from Epic Games Store',
        'start_url': '/epic-free-games-scraper/',
        'display': 'standalone',
        'background_color': '#0a0a0a',
        'theme_color': '#0078f2',
        'icons': [{'src': 'images/favicon.svg', 'sizes': 'any', 'type': 'image/svg+xml'}],
    }
    path = 'website/manifest.json'
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, indent=2)
    print(f"Generated {path}")


def generate_sw():
    """Generate minimal service worker for offline caching."""
    sw = """const CACHE = 'epic-free-games-v3';
const URLS = ['/epic-free-games-scraper/', '/epic-free-games-scraper/css/styles.css',
    '/epic-free-games-scraper/css/timeline.css', '/epic-free-games-scraper/js/app.js',
    '/epic-free-games-scraper/js/upcoming.js', '/epic-free-games-scraper/js/timeline.js',
    '/epic-free-games-scraper/js/stats.js', '/epic-free-games-scraper/js/search.js',
    '/epic-free-games-scraper/data/browse.json'];
self.addEventListener('install', event => {
    event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(URLS)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', event => {
    event.waitUntil(caches.keys().then(keys => Promise.all(keys
        .filter(key => key.startsWith('epic-free-games-') && key !== CACHE)
        .map(key => caches.delete(key)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', event => {
    const url = new URL(event.request.url);
    if (event.request.method !== 'GET' || url.origin !== self.location.origin || !URLS.includes(url.pathname)) return;
    event.respondWith(fetch(event.request).then(response => {
        if (response.ok) {
            const copy = response.clone();
            event.waitUntil(caches.open(CACHE).then(cache => cache.put(event.request, copy)).catch(() => {}));
        }
        return response;
    }).catch(async () => (await caches.match(event.request)) || Response.error()));
});
"""
    with open('website/sw.js', 'w', encoding='utf-8') as f:
        f.write(sw)
    print("Generated website/sw.js")


def generate_rss(data):
    """Generate RSS/Atom feed for new free games."""
    stats = data['statistics']
    games = data['allGames'][:50]
    now_iso = datetime.now(timezone.utc).isoformat()
    items = []
    for g in games:
        title = html.escape(g['name'])
        link = html.escape(g['link'])
        desc = html.escape(g.get('description') or g['name'])
        date = g.get('firstFreeDate') or now_iso
        items.append(f"""    <item>
      <title>{title}</title>
      <link>{link}</link>
      <description>{desc}</description>
      <pubDate>{date}</pubDate>
      <guid isPermaLink="false">{g['epicId']}-{date}</guid>
    </item>""")
    feed = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">
  <channel>
    <title>Epic Games Free Games</title>
    <link>https://evenwebb.github.io/epic-free-games-scraper/</link>
    <description>Complete history of {stats['totalGames']}+ free games from Epic Games Store</description>
    <atom:link href="https://evenwebb.github.io/epic-free-games-scraper/feed.xml" rel="self" type="application/rss+xml"/>
    <lastBuildDate>{now_iso}</lastBuildDate>
{chr(10).join(items)}
  </channel>
</rss>"""
    with open('website/feed.xml', 'w', encoding='utf-8') as f:
        f.write(feed)
    print("Generated website/feed.xml")


def generate_ics(data):
    """Generate iCalendar file for upcoming free games."""
    upcoming = data.get('upcomingGames', [])
    now_utc = datetime.now(timezone.utc)
    events = []
    for g in upcoming:
        try:
            start = datetime.fromisoformat(g['startDate'].replace('Z', '+00:00'))
            end = datetime.fromisoformat(g['endDate'].replace('Z', '+00:00'))
        except (ValueError, TypeError, KeyError):
            continue
        uid = f"{g['epicId']}-{start.strftime('%Y%m%d')}@epic-free-games"
        events.append(f"""BEGIN:VEVENT
UID:{uid}
DTSTART:{start.strftime('%Y%m%dT%H%M%SZ')}
DTEND:{end.strftime('%Y%m%dT%H%M%SZ')}
SUMMARY:{g['name']} - FREE on Epic Games
DESCRIPTION:Claim free at {g['link']}
CATEGORIES:Games
END:VEVENT""")
    ics = f"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Epic Free Games Tracker//EN
X-WR-CALNAME:Epic Games Free Games
X-PUBLISHED-TTL:PT12H
REFRESH-INTERVAL;VALUE=DURATION:PT12H
METHOD:PUBLISH
{chr(10).join(events) if events else ''}
END:VCALENDAR
"""
    with open('website/calendar.ics', 'w', encoding='utf-8') as f:
        f.write(ics)
    print(f"Generated website/calendar.ics ({len(upcoming)} upcoming games)")


def generate_api_latest(data):
    """Generate minimal /api/latest.json endpoint for bots/scripts."""
    current = data.get('currentGames', [])
    latest = {
        'updated': data['lastUpdated'],
        'freeNow': [{'name': g['name'], 'link': g['link'],
                      'endDate': g.get('endDate'), 'seller': g.get('sellerName'),
                      'originalPrice': g.get('originalPrice'), 'currency': g.get('currency')}
                     for g in current],
        'upcoming': [{'name': g['name'], 'link': g['link'],
                       'startDate': g.get('startDate'), 'endDate': g.get('endDate'),
                       'seller': g.get('sellerName')}
                      for g in data.get('upcomingGames', [])[:5]],
    }
    ensure_directory('website/api')
    with open('website/api/latest.json', 'w', encoding='utf-8') as f:
        json.dump(latest, f, indent=2, ensure_ascii=False)
    print(f"Generated website/api/latest.json ({len(current)} current, {len(data.get('upcomingGames', []))} upcoming)")


def generate_game_pages(data):
    """Generate individual game detail pages."""
    all_games = data['allGames']
    ensure_directory('website/game')
    count = 0
    for g in all_games:
        slug = g['detailSlug']
        name = html.escape(g['name'])
        seller = html.escape(g.get('sellerName') or 'Unknown')
        desc = html.escape(g.get('description') or '')
        link = html.escape(g['link'])
        img = html.escape(g.get('image') or '')
        price = g.get('originalPrice')
        currency = g.get('currency', 'GBP')
        price_str = format_price(price, currency) if price else 'Unknown'
        dur = g.get('freeDurationHours')
        dur_str = f'{int(dur/24)} days' if dur and dur >= 24 else (f'{int(dur)} hours' if dur else 'Unknown')
        fc = g.get('freeCount', 1)
        tags_html = ''
        tags = g.get('tagNames')
        if tags:
            real_tags = [t for t in tags.split(',') if not t.strip().isdigit()]
            if real_tags:
                tags_html = ' '.join(f'<span class="badge badge-tag">{html.escape(t)}</span>' for t in real_tags)
        offer_type = html.escape(g.get('offerLabel', 'Unclassified offer'))
        listing_status = g.get('listingStatus') or ''
        code_only = 'Yes' if g.get('isCodeRedemptionOnly') else 'No'
        first_free_raw = g.get('firstFreeDate', '')[:10] if g.get('firstFreeDate') else ''
        last_free_raw = g.get('lastFreeDate', '')[:10] if g.get('lastFreeDate') else ''

        def fmt_date(date_str):
            try:
                d = datetime.strptime(date_str, '%Y-%m-%d')
                return d.strftime('%B %d, %Y')
            except (ValueError, TypeError):
                return date_str

        first_free = fmt_date(first_free_raw) if first_free_raw else ''
        last_free = fmt_date(last_free_raw) if last_free_raw else ''

        # Build full page URL and image URL for SEO
        page_url = f'https://evenwebb.github.io/epic-free-games-scraper/game/{slug}.html'
        img_url = f'https://evenwebb.github.io/epic-free-games-scraper/{img}' if img else ''
        desc_clean = desc[:157] + '...' if len(desc) > 160 else desc
        rating = g.get('rating')

        # OG image tags
        og_img_tags = ''
        if img_url:
            og_img_tags = f'''
    <meta property="og:image" content="{img_url}">
    <meta property="og:image:width" content="1200">
    <meta property="og:image:height" content="630">
    <meta property="og:image:alt" content="{name}">
    <meta name="twitter:image" content="{img_url}">'''

        # JSON-LD VideoGame structured data
        jsonld_parts = [f'''    <script type="application/ld+json">
    {{
        "@context": "https://schema.org",
        "@type": "VideoGame",
        "name": "{name.replace(chr(34), chr(92)+chr(34))}",
        "url": "{link}",
        "description": "{(g.get('description') or '').replace(chr(34), chr(92)+chr(34))[:500]}",
        "operatingSystem": "Windows",
        "applicationCategory": "Game",
        "offers": {{
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "{currency}"
        }},
        "author": {{
            "@type": "Organization",
            "name": "{seller.replace(chr(34), chr(92)+chr(34))}"
        }}''']
        if img_url:
            jsonld_parts.append(f''',
        "image": "{img_url}"''')
        if rating:
            jsonld_parts.append(f''',
        "aggregateRating": {{
            "@type": "AggregateRating",
            "ratingValue": "{rating}",
            "bestRating": "5"
        }}''')
        jsonld_parts.append(f'''
    }}
    </script>''')
        game_jsonld = ''.join(jsonld_parts)

        # Breadcrumb JSON-LD
        breadcrumb_jsonld = f'''    <script type="application/ld+json">
    {{
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {{
                "@type": "ListItem",
                "position": "1",
                "name": "Epic Games Free Games History",
                "item": "https://evenwebb.github.io/epic-free-games-scraper/"
            }},
            {{
                "@type": "ListItem",
                "position": "2",
                "name": "{name.replace(chr(34), chr(92)+chr(34))}"
            }}
        ]
    }}
    </script>'''

        rating_val = g.get('rating')

        # Build meta line parts
        meta_line = f'{html.escape(seller)} <span class="meta-sep">·</span> PC'

        # Build stats grid
        stats_cards = []
        stats_cards.append(f'''                    <div class="detail-stat-card">
                        <span class="detail-stat-value price-highlight">{price_str}</span>
                        <span class="detail-stat-label">Normal Price</span>
                    </div>''')
        stats_cards.append(f'''                    <div class="detail-stat-card">
                        <span class="detail-stat-value">{dur_str}</span>
                        <span class="detail-stat-label">Free Duration</span>
                    </div>''')
        if rating_val:
            stars = '★' * min(5, round(rating_val))
            stats_cards.append(f'''                    <div class="detail-stat-card">
                        <span class="detail-stat-value rating-highlight">{stars} {rating_val}/5</span>
                        <span class="detail-stat-label">Epic Rating</span>
                    </div>''')
        stats_cards.append(f'''                    <div class="detail-stat-card">
                        <span class="detail-stat-value">{fc}×</span>
                        <span class="detail-stat-label">Times Free</span>
                    </div>''')
        stats_html = '\n'.join(stats_cards)

        # Tags section
        tags_section = f'<div class="detail-tags-section">{tags_html}</div>' if tags_html else ''

        # Promotion timeline items
        promo_items = []
        if first_free and last_free:
            if first_free == last_free:
                date_str = first_free
            else:
                date_str = f'{first_free} - {last_free}'
            promo_items.append(f'''                    <div class="promo-item current">
                        <div class="promo-date">{date_str}</div>
                        <div class="promo-meta">Free period</div>
                    </div>''')
        elif first_free:
            promo_items.append(f'''                    <div class="promo-item current">
                        <div class="promo-date">{first_free}</div>
                        <div class="promo-meta">Free period</div>
                    </div>''')
        elif last_free:
            promo_items.append(f'''                    <div class="promo-item current">
                        <div class="promo-date">{last_free}</div>
                        <div class="promo-meta">Free period</div>
                    </div>''')
        promo_html = '\n'.join(promo_items) if promo_items else '<p>No promotion history available.</p>'

        html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{name} - Epic Games Free Games History</title>
    <meta name="description" content="{desc_clean}">
    <meta name="robots" content="index, follow">
    <link rel="canonical" href="{page_url}">
    <meta property="og:title" content="{name} - Epic Games Free Games History">
    <meta property="og:description" content="{desc_clean}">
    <meta property="og:type" content="website">
    <meta property="og:url" content="{page_url}">
    <meta property="og:site_name" content="Epic Games Free Games Tracker">
    <meta property="og:locale" content="en_GB">{og_img_tags}
    <meta name="twitter:card" content="summary_large_image">
    <meta name="twitter:title" content="{name} - Epic Games Free Games History">
    <meta name="twitter:description" content="{desc_clean}">
    <link rel="icon" type="image/svg+xml" href="/epic-free-games-scraper/favicon.svg">
    <link rel="stylesheet" href="../css/styles.css">
{game_jsonld}
{breadcrumb_jsonld}
</head>
<body class="page-detail">
    <header class="site-header">
        <div class="container">
            <nav aria-label="Breadcrumb">
                <a href="../">&larr; Back to all games</a>
            </nav>
            <h1>{name}</h1>
            <div class="detail-meta-line">{meta_line}</div>
            <p class="detail-meta-line">Offer type: <strong>{offer_type}</strong></p>
        </div>
    </header>
    <main class="container game-detail">
        <div class="game-detail-hero">
            <div class="game-detail-image-wrapper">
                {f'<img src="../{img}" alt="{name}">' if img else '<div class="no-image">No Image Available</div>'}
            </div>
            <div class="game-detail-main">
                <div class="detail-stats-grid">
{stats_html}
                </div>
                {tags_section}
                {f'<p class="detail-desc">{desc}</p>' if desc else ''}
                <a href="{link}" target="_blank" rel="noopener" class="detail-cta">View on Epic Games Store &#x2197;</a>
            </div>
        </div>
        <div class="detail-promo-history">
            <h2>Promotion History</h2>
            <div class="promo-timeline">
{promo_html}
            </div>
        </div>
    </main>
</body>
</html>"""
        with open(f'website/game/{slug}.html', 'w', encoding='utf-8') as f:
            f.write(html_content)
        count += 1
    print(f"Generated {count} game detail pages in website/game/")


def generate_robots_txt():
    """Generate robots.txt allowing all crawlers, pointing to sitemap."""
    robots = """User-agent: *
Allow: /
Sitemap: https://evenwebb.github.io/epic-free-games-scraper/sitemap.xml
"""
    with open('website/robots.txt', 'w', encoding='utf-8') as f:
        f.write(robots)
    print("Generated website/robots.txt")


def generate_sitemap_xml(data):
    """Generate sitemap.xml with all pages."""
    all_games = data['allGames']
    lastmod = data['lastUpdated'][:10]  # YYYY-MM-DD

    urls = [f"""  <url>
    <loc>https://evenwebb.github.io/epic-free-games-scraper/</loc>
    <lastmod>{lastmod}</lastmod>
    <changefreq>daily</changefreq>
    <priority>1.0</priority>
  </url>"""]

    for g in all_games:
        slug = g['detailSlug']
        game_lastmod = (g.get('lastFreeDate') or g.get('firstFreeDate') or lastmod)[:10]
        urls.append(f"""  <url>
    <loc>https://evenwebb.github.io/epic-free-games-scraper/game/{slug}.html</loc>
    <lastmod>{game_lastmod}</lastmod>
    <changefreq>weekly</changefreq>
    <priority>0.8</priority>
  </url>""")

    sitemap = f"""<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
{chr(10).join(urls)}
</urlset>
"""
    with open('website/sitemap.xml', 'w', encoding='utf-8') as f:
        f.write(sitemap)
    print(f"Generated website/sitemap.xml ({len(all_games) + 1} URLs)")


def generate_favicon():
    """Generate SVG favicon with gamepad icon."""
    favicon = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" style="stop-color:#0078f2"/>
      <stop offset="100%" style="stop-color:#00d4ff"/>
    </linearGradient>
  </defs>
  <rect width="100" height="100" rx="20" fill="url(#bg)"/>
  <text x="50" y="68" font-size="60" text-anchor="middle" fill="white" font-family="sans-serif" font-weight="bold">&#x1F3AE;</text>
</svg>'''
    with open('website/favicon.svg', 'w', encoding='utf-8') as f:
        f.write(favicon)
    print("Generated website/favicon.svg")


def generate_website():
    """Main function to generate complete website"""
    print("=" * 60)
    print("Epic Games Free Games Website Generator")
    print("=" * 60)

    # Initialize database
    db = DatabaseManager()

    # Create website directory structure
    print("\nCreating directory structure...")
    directories = [
        'website',
        'website/css',
        'website/js',
        'website/data',
        'website/images',
        'website/api',
        'website/game',
    ]
    for directory in directories:
        ensure_directory(directory)

    # Export data
    data = export_data_json(db)

    # Generate all files
    generate_html(data)
    generate_manifest()
    generate_sw()
    generate_robots_txt()
    generate_sitemap_xml(data)
    generate_favicon()
    generate_rss(data)
    generate_ics(data)
    generate_api_latest(data)
    generate_game_pages(data)

    # Copy images
    copy_images(db)

    print("\n" + "=" * 60)
    print("Website generation complete!")
    print(f"Website location: {os.path.abspath('website/')}")
    print(f"Open website/index.html in your browser to view")
    print("=" * 60)

if __name__ == '__main__':
    generate_website()
