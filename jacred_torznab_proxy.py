import os
import requests
from flask import Flask, request, Response, jsonify
from xml.sax.saxutils import escape
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import sys
import hashlib
import logging
from logging.handlers import RotatingFileHandler
import re

app = Flask(__name__)

# Configure JacRed base URL via env var; default to local jacred service
JACRED_BASE = os.environ.get('JACRED_BASE_URL', 'http://127.0.0.1:9117')
JACRED_APIKEY = os.environ.get('JACRED_APIKEY', '')  # API key for JacRed
# Prowlarr Test calls /api?t=search&extended=1 without q. JacRed returns an empty list
# for no-query searches, so we use this fallback query for validation/recent-feed calls.
PROWLARR_TEST_QUERY = os.environ.get('PROWLARR_TEST_QUERY', 'test')
# By default do NOT forward apikey received from Prowlarr to JacRed.
# Prowlarr's API key may be just a local dummy key; JacRed should use JACRED_APIKEY above.
FORWARD_CLIENT_APIKEY = os.environ.get('FORWARD_CLIENT_APIKEY', 'false').lower() in ('1', 'true', 'yes', 'on')
APPEND_TRACKER_TO_TITLE = os.environ.get('APPEND_TRACKER_TO_TITLE', 'true').lower() in ('1', 'true', 'yes', 'on')
VERSION = '0.1.5'
LOCAL_TZ_NAME = os.environ.get('TZ', 'UTC')

# Configure logging
log_level = os.environ.get('LOG_LEVEL', 'INFO').upper()
log_file = os.environ.get('LOG_FILE', '/tmp/jacred_proxy.log')

# Create logger
logger = logging.getLogger(__name__)
logger.setLevel(getattr(logging, log_level, logging.INFO))

# Create rotating file handler
try:
    file_handler = RotatingFileHandler(log_file, maxBytes=10485760, backupCount=5)
    file_handler.setLevel(getattr(logging, log_level, logging.INFO))
    
    # Create console handler
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(getattr(logging, log_level, logging.INFO))
    
    # Create formatter
    formatter = logging.Formatter(
        '%(asctime)s - %(name)s - %(levelname)s - [%(funcName)s:%(lineno)d] - %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )
    
    file_handler.setFormatter(formatter)
    console_handler.setFormatter(formatter)
    
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
except Exception as e:
    print(f"Failed to setup logging: {e}", file=sys.stderr)

logger.info("JacRed Torznab Proxy started")
logger.info(f"JACRED_BASE: {JACRED_BASE}")
logger.info(f"PROWLARR_TEST_QUERY: {PROWLARR_TEST_QUERY}")
logger.info(f"FORWARD_CLIENT_APIKEY: {FORWARD_CLIENT_APIKEY}")
logger.info(f"APPEND_TRACKER_TO_TITLE: {APPEND_TRACKER_TO_TITLE}")
logger.info(f"Log level: {log_level}")


def _safe_get(obj, *keys, default=""):
    for k in keys:
        v = obj.get(k)
        if v:
            return v
    return default


def _build_display_title(torrent):
    title = str(_safe_get(torrent, 'Title', 'title', 'name', default='Unknown'))
    suffixes = []

    info_obj = torrent.get('info')
    if isinstance(info_obj, dict):
        voices = info_obj.get('voices')
        if isinstance(voices, (list, set, tuple)):
            voices_list = [str(voice) for voice in voices if voice]
            if voices_list:
                suffixes.append(f"[{' '.join(voices_list)}].rus")
            else:
                suffixes.append("[].rus")
        else:
            suffixes.append("[].rus")
    else:
        suffixes.append("[].rus")

    if APPEND_TRACKER_TO_TITLE:
        tracker = _safe_get(torrent, 'Tracker', 'Indexer')
        if tracker:
            suffixes.append(f"[tracker: {tracker}]")

    return f"{title} | {' | '.join(suffixes)}"


def wrap_in_xml(items_xml):
    return f'''<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
    <channel>
        <title>JacRed Proxy</title>
        <description>Torznab wrapper</description>
        <link>http://localhost:5002/</link>
        <language>en-us</language>
        <category>search</category>
        {items_xml}
    </channel>
</rss>'''

def get_caps_xml():
    return '''<?xml version="1.0" encoding="UTF-8"?>
    <caps>
      <server version="1.0" title="JacRed Proxy" strapline="Torznab Wrapper" email="info@localhost" url="http://localhost:5002/api"/>
      
      <searching>
        <search available="yes" supportedParams="q,cat"/>
        <tv-search available="yes" supportedParams="q,cat,season,ep"/>
        <movie-search available="yes" supportedParams="q,cat"/>
      </searching>
      
      <categories>
        <category id="2000" name="Movies"/>
        <category id="5000" name="TV"/>
      </categories>
    </caps>'''

def _strip_trailing_year(query):
    if not query:
        return query

    cleaned = re.sub(r'\s*\b(19|20)\d{2}\b\s*$', '', query).strip()
    return cleaned or query



def _get_local_timezone():
    try:
        return ZoneInfo(LOCAL_TZ_NAME)
    except Exception:
        logger.warning(f"Invalid TZ '{LOCAL_TZ_NAME}', falling back to UTC")
        return timezone.utc


def _normalize_iso_datetime_for_python(value):
    """Normalize JacRed/.NET-like ISO datetimes for Python datetime.fromisoformat.

    JacRed can return 7 fractional-second digits, for example:
    2024-07-02T08:15:01.7861059Z
    Python supports up to 6 microsecond digits, so truncate the fractional part.
    """
    raw = str(value).strip()

    # Convert Zulu suffix to explicit UTC offset for datetime.fromisoformat().
    if raw.endswith('Z'):
        raw = raw[:-1] + '+00:00'

    # Truncate fractional seconds to 6 digits, preserving timezone offset.
    # Examples:
    #   2024-07-02T08:15:01.7861059+00:00 -> 2024-07-02T08:15:01.786105+00:00
    #   2024-10-13T02:15:01.7653521   -> 2024-10-13T02:15:01.765352
    raw = re.sub(
        r'(T\d{2}:\d{2}:\d{2}\.)(\d{6})\d+(?=([+-]\d{2}:?\d{2}|$))',
        r'\1\2',
        raw,
    )

    return raw


def _format_torznab_pubdate(value=None):
    """Return an RFC 2822 date for RSS/Torznab.

    JacRed commonly returns PublishDate without a timezone, for example
    2026-03-09T20:38:00. Treat naive dates as local time from TZ and then
    convert to UTC. This prevents local time being incorrectly marked as +0000,
    which makes Prowlarr show releases as being in the future, e.g. -180 min.
    """
    local_tz = _get_local_timezone()

    try:
        if value:
            raw = _normalize_iso_datetime_for_python(value)
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=local_tz)
        else:
            dt = datetime.now(timezone.utc)

        dt_utc = dt.astimezone(timezone.utc)
        return dt_utc.strftime('%a, %d %b %Y %H:%M:%S +0000')
    except Exception as e:
        logger.warning(f"Failed to parse PublishDate '{value}': {e}")
        return datetime.now(timezone.utc).strftime('%a, %d %b %Y %H:%M:%S +0000')




def _to_int(value, default=0):
    try:
        if value is None or value == '':
            return default
        return int(value)
    except (TypeError, ValueError):
        return default

def _normalize_category_id(value):
    if isinstance(value, list):
        value = value[0] if value else ''
    if isinstance(value, str):
        value = value.strip()
        if value.startswith('[') and value.endswith(']'):
            value = value[1:-1].strip()
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def get_jacred_torrents(query, tracker=None, category=None, apikey=None):
    params = {}
    if query:
        params['Query'] = query  # JacRed uses 'Query' (capital Q)
    if tracker:
        params['Tracker'] = tracker
    if category:
        params['Category'] = category
    
    # Prefer the JacRed API key from environment. The apikey Prowlarr sends to this proxy
    # may be a local/dummy key and should not be forwarded to JacRed unless explicitly enabled.
    if FORWARD_CLIENT_APIKEY and apikey:
        params['apikey'] = apikey
        logger.debug("[JACRED] Using apikey from request parameter")
    elif JACRED_APIKEY:
        params['apikey'] = JACRED_APIKEY
        logger.debug("[JACRED] Using JACRED_APIKEY from environment variable")
    elif apikey:
        params['apikey'] = apikey
        logger.debug("[JACRED] JACRED_APIKEY is empty, falling back to request apikey")
    else:
        logger.warning("[JACRED] No apikey available - request will fail with 401")

    try:
        url = f"{JACRED_BASE}/api/v2.0/indexers/all/results"
        
        # Log the request being sent
        log_params = params.copy()
        if 'apikey' in log_params and log_params['apikey']:
            log_params['apikey'] = '***REDACTED***'  # Hide sensitive API key
        logger.info(f"[JACRED] Querying: {url}")
        logger.debug(f"[JACRED] Params: {log_params}")
        
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        
        # Log successful response
        logger.info(f"[JACRED] Response: {resp.status_code}, {len(resp.content)} bytes")
        
    except requests.exceptions.Timeout:
        logger.error(f"[JACRED] Timeout (15s): {url}")
        return []
    except requests.exceptions.ConnectionError as e:
        logger.error(f"[JACRED] Connection error: {e}")
        return []
    except requests.exceptions.HTTPError as e:
        logger.error(f"[JACRED] HTTP {resp.status_code}: {e}")
        logger.debug(f"[JACRED] Response: {resp.text[:200] if resp.text else '(empty)'}")
        return []
    except Exception as e:
        logger.exception(f"[JACRED] Error: {e}")
        return []

    if isinstance(data, dict) and 'Results' in data:
        results = data['Results']
        logger.info(f"[JACRED] Parsed {len(results)} torrents")
        return results
    elif isinstance(data, list):
        logger.info(f"[JACRED] Parsed {len(data)} torrents (list response)")
        return data

    logger.warning(f"[JACRED] Unexpected response format: {type(data)}")
    return []


# Modified to accept assigned_cat explicitly as a parameter
def torrent_to_xml_item(torrent, assigned_cat):
    display_title = _build_display_title(torrent)

    magnet_url = _safe_get(torrent, 'MagnetUri', 'Magnet', 'Link', default='')
    details_url = _safe_get(torrent, 'Details', 'details', 'Comments', 'comments', 'url', default='')
    size = _to_int(_safe_get(torrent, 'Size', default=0), 0)
    indexer_name = _safe_get(torrent, 'Tracker', 'Indexer', default='JacRed')

    # JacRed's Peers field is effectively leechers, while Torznab's peers attr
    # is expected by Prowlarr as total peers. If we send leechers as peers,
    # Prowlarr displays negative leechers, e.g. 10 / -10.
    seeders = _to_int(_safe_get(torrent, 'Seeders', default=0), 0)
    leechers = _to_int(_safe_get(torrent, 'Peers', 'Leechers', default=0), 0)
    total_peers = max(seeders + leechers, seeders)
    
    infohash = _safe_get(torrent, 'InfoHash', 'Hash')
    if not infohash and 'btih:' in magnet_url:
        match = re.search(r'btih:([a-fA-F0-9]+)', magnet_url)
        if match:
            infohash = match.group(1)

    safe_title = escape(str(display_title))
    safe_link = escape(str(magnet_url))
    safe_details = escape(str(details_url))
    safe_indexer = escape(str(indexer_name))
    guid_value = infohash or details_url or magnet_url or hashlib.md5(safe_title.encode()).hexdigest()

    return f'''
    <item>
        <title>{safe_title}</title>
        <guid isPermaLink="false">{escape(str(guid_value))}</guid>
        <link>{safe_link}</link>
        <comments>{safe_details}</comments>
        <pubDate>{_format_torznab_pubdate(_safe_get(torrent, 'PublishDate', 'publishDate', 'createTime'))}</pubDate>
        <size>{size}</size>
        <enclosure url="{safe_link}" length="{size}" type="application/x-bittorrent" />
        
        <category>{assigned_cat}</category>
        <indexer id="{safe_indexer}">{safe_indexer}</indexer>
        <jackettindexer id="{safe_indexer}">{safe_indexer}</jackettindexer>
        
        <torznab:attr name="infohash" value="{infohash.upper() if infohash else ''}" />
        <torznab:attr name="seeders" value="{seeders}" />
        <torznab:attr name="peers" value="{total_peers}" />
        <torznab:attr name="leechers" value="{leechers}" />
        <torznab:attr name="site" value="{safe_indexer}" />
        <torznab:attr name="category" value="{assigned_cat}" />
        
        <torznab:attr name="language" value="ru-RU" />
        <torznab:attr name="lang" value="ru" />
    </item>'''


@app.route('/version', methods=['GET'])
def version():
    logger.info("Version endpoint called")
    try:
        resp = requests.get(f"{JACRED_BASE}/version", timeout=5)
        if resp.status_code == 200:
            logger.debug(f"JacRed version: {resp.json()}")
            return jsonify(resp.json())
    except Exception as e:
        logger.warning(f"Failed to get JacRed version: {e}")
    return jsonify({"version": VERSION})


@app.route('/lastupdatedb', methods=['GET'])
def lastupdatedb():
    logger.info("Last update DB endpoint called")
    try:
        resp = requests.get(f"{JACRED_BASE}/lastupdatedb", timeout=5)
        if resp.status_code == 200:
            logger.debug(f"JacRed last update: {resp.json()}")
            return jsonify(resp.json())
    except Exception as e:
        logger.warning(f"Failed to get JacRed last update: {e}")
    return jsonify({"lastupdatedb": ""})


@app.route('/api')
def torznab_api():
    t = request.args.get('t')
    apikey = request.args.get('apikey')
    
    # Log all request parameters for debugging
    all_args = request.args.to_dict()
    logger.info(f"[TORZNAB] API called - Type: {t}, APIKey present: {bool(apikey)}")
    logger.debug(f"[TORZNAB] All args: {all_args}")
    logger.debug(f"[TORZNAB] Headers: {dict(request.headers)}")
    # 1. Handle Capabilities Check
    if t == 'caps':
        logger.info("Returning capabilities")
        return Response(get_caps_xml(), mimetype='application/xml')

    # --- NEW: Assign category globally based on what AIOStreams requested ---
    # Default fallback to "2000" (Movies) if t is 'search' or anything else
    assigned_cat = "2000"
    if t == 'tvsearch':
        assigned_cat = "5000"
        logger.debug("Search type: TV - assigning category 5000")
    elif t in ('movie', 'moviesearch'):
        assigned_cat = "2000"
        logger.debug("Search type: Movie - assigning category 2000")
    else:
        logger.debug(f"Search type: {t} - defaulting to category 2000")

    # 2. Handle Search
    query = request.args.get('q') or request.args.get('Query')
    if query:
        query = _strip_trailing_year(query)
    else:
        # Prowlarr Test calls /api?t=search&extended=1 without q. JacRed returns
        # no results without Query, so use a stable fallback query for validation.
        query = PROWLARR_TEST_QUERY
        logger.info(f"[TORZNAB] No query supplied; using fallback query: '{query}'")

    # Do not forward multi-category values such as '2000,5000' to JacRed.
    # We only use request category to shape the returned XML category.
    cat_arg = request.args.get('cat') or request.args.get('Category')
    if cat_arg:
        first_cat = str(cat_arg).split(',')[0].strip()
        if first_cat in ('2000', '5000'):
            assigned_cat = first_cat

    logger.info(f"[TORZNAB] Executing search - Type: {t}, Query: '{query}', APIKey: {'***REDACTED***' if apikey else 'NOT PROVIDED'}")
    torrents = get_jacred_torrents(query, apikey=apikey) 
    logger.info(f"[TORZNAB] Got {len(torrents)} torrents from JacRed")
    
    xml_items = []
    for tor in torrents:
        # Pass the request-determined category down to every single item
        xml_items.append(torrent_to_xml_item(tor, assigned_cat))
    
    items_block = "".join(xml_items)
    final_xml = wrap_in_xml(items_block)
    
    logger.debug(f"Returning XML response with {len(xml_items)} items")
    return Response(final_xml, mimetype='application/xml')


@app.route('/api/v2.0/indexers/<status>/results', methods=['GET'])
def jackett_results(status):
    query = request.args.get('Query') or request.args.get('q') or request.args.get('query')
    if not query:
        logger.warning("[JACKETT] Endpoint called without query")
        return jsonify({"Results": []})

    tracker = request.args.get('Tracker') or request.args.get('tracker')
    category = request.args.get('Category') or request.args.get('category')
    apikey = request.args.get('apikey')

    logger.info(f"[JACKETT] Query: '{query}', APIKey: {'***REDACTED***' if apikey else 'NOT PROVIDED'}")
    torrents = get_jacred_torrents(query, tracker=tracker, category=category, apikey=apikey)
    logger.info(f"[JACKETT] Processing {len(torrents)} torrents")

    results = []
    for t in torrents:
        title = _build_display_title(t)
        
        link = _safe_get(t, 'Details', 'MagnetUri', 'link', 'url')
        size = int(_safe_get(t, 'Size', default=0) or 0)
        seeders = int(_safe_get(t, 'Seeders', default=0) or 0)
        leechers = int(_safe_get(t, 'Peers', 'Leechers', default=0) or 0)
        infohash = _safe_get(t, 'MagnetUri', 'InfoHash', 'info_hash', 'hash')

        results.append({
            "Title": title,
            "Link": link,
            "Size": size,
            "Seeders": seeders,
            "Leechers": leechers,
            "InfoHash": infohash,
        })

    logger.info(f"[JACKETT] Returning {len(results)} results")
    return jsonify({"Results": results})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5002))
    host = os.environ.get('HOST', '0.0.0.0')
    logger.info(f"Starting JacRed Torznab Proxy on {host}:{port}")
    logger.info(f"Proxy configured for JacRed at {JACRED_BASE}")
    app.run(host=host, port=port)
