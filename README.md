# JacRed Torznab Proxy

A Python Flask application that wraps the JacRed API and exposes it as a Torznab-compatible indexer. This allows applications that support Torznab feeds (like Sonarr, Radarr, and other *arr stack applications) to search and retrieve torrents from JacRed. 

## ⚠️ Important: Custom Behavior Notice

This version includes optimizations specifically designed for **AIOStreams**. Be aware of the following modifications:

- **Title Enrichment**: Audio tracks, `[rus]` tags, and the original JacRed tracker are automatically added to titles for better identification
  - ⚠️ Note: Non-Russian content from other sources may be incorrectly flagged as Russian
- **Year Stripping**: Trailing year information is removed from titles to improve search accuracy
- **Category Matching**: The proxy returns the requested category (movie or TV) instead of a default category
  - This ensures better filtering with AIOStreams and prevents results from being dropped

**Want the original behavior?** You can modify the `torrent_to_xml_item()` and `_strip_trailing_year()` functions in the code to disable these features.

## Features

- **Torznab API Compatibility**: Full Torznab protocol support for seamless integration with *arr applications
- **Movie & TV Search**: Supports movie searches and TV series searches with season/episode filtering
- **API Key Support**: Optional API key authentication for both JacRed and the proxy
- **Magnet Link Generation**: Converts torrents to magnet links for direct downloading
- **Metadata Extraction**: Extracts voice tracks and additional torrent metadata
- **Comprehensive Logging**: Rotating file-based logging with configurable log levels
- **Docker Ready**: Includes Dockerfile for containerized deployment
- **Robust Error Handling**: Graceful handling of connection timeouts and HTTP errors

## Supported Endpoints

### `/api`
Main Torznab API endpoint supporting the following search types:

- `t=caps` - Returns server capabilities
- `t=search` - General search (defaults to Movies)
- `t=moviesearch?q=<query>` - Search for movies
- `t=tvsearch?q=<query>&season=<s>&ep=<e>` - Search for TV shows

### `/api/v2.0/indexers/<status>/results`
Jackett-style REST API endpoint for direct torrent searches.

### `/version`
Returns the proxy version.

### `/lastupdatedb`
Returns the last JacRed database update time.

## Installation

### Prerequisites

- Python 3.9 or higher
- Flask 2.0+
- Requests library

### Local Setup

1. **Clone the repository**
   ```bash
   git clone https://github.com/leonti98/Jacred_proxy.git
   cd Jacred_proxy
   ```

2. **Create a virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate  # On Windows: venv\Scripts\activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Set environment variables** (optional)
   ```bash
   export JACRED_BASE_URL="http://127.0.0.1:9117"
   export JACRED_APIKEY="your-api-key"
   export PORT=5002
   export HOST="0.0.0.0"
   export LOG_LEVEL="INFO"
   export LOG_FILE="/tmp/jacred_proxy.log"
   export APPEND_TRACKER_TO_TITLE="true"
   ```

5. **Run the application**
   ```bash
   python jacred_torznab_proxy.py
   ```

The proxy will be available at `http://localhost:5002`

## Docker Deployment

### Build the Docker Image

```bash
docker build -t jacred-proxy:latest .
```

### Run with Docker

```bash
docker run -d \
  --name jacred-proxy \
  -p 5002:5002 \
  -e JACRED_BASE_URL="http://jacred:9117" \
  -e JACRED_APIKEY="your-api-key" \
  -e LOG_LEVEL="INFO" \
  jacred-proxy:latest
```

### Docker Compose Example

```yaml
version: '3.8'

services:
  jacred-proxy:
    image: jacred-proxy:latest
    ports:
      - "5002:5002"
    environment:
      JACRED_BASE_URL: "http://jacred:9117"
      JACRED_APIKEY: "your-api-key"
      LOG_LEVEL: "INFO"
      LOG_FILE: "/tmp/jacred_proxy.log"
      APPEND_TRACKER_TO_TITLE: "true"
    depends_on:
      - jacred
```

## Configuration

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `JACRED_BASE_URL` | `http://127.0.0.1:9117` | Base URL of the JacRed service |
| `JACRED_APIKEY` | `` | API key for JacRed authentication (optional) |
| `PORT` | `5002` | Port the proxy listens on |
| `HOST` | `0.0.0.0` | Host address the proxy binds to |
| `LOG_LEVEL` | `INFO` | Logging level (DEBUG, INFO, WARNING, ERROR, CRITICAL) |
| `LOG_FILE` | `/tmp/jacred_proxy.log` | Path to the log file |
| `APPEND_TRACKER_TO_TITLE` | `true` | Append the original JacRed tracker to release titles |

## Usage

### Adding to AIOSreams
1. Navigate to plugins → marketplace
2. Search for "Torznab" and input 
    - url to proxy
    - api key if set
    - /api as the path
3. Save and test the connection

### Adding to Sonarr/Radarr

1. Navigate to Settings → Indexers
2. Click the **+** button to add a new indexer
3. Select **Torznab** from the list
4. Configure with the following settings:
   - **Name**: JacRed Proxy
   - **URL**: `http://<proxy-host>:5002/api`
   - **API Key**: (leave empty or provide as configured)
5. Click **Test** to verify connectivity
6. Save the indexer

### Search Examples

**Movie Search:**
```
http://localhost:5002/api?t=moviesearch&q=Inception
```

**TV Series Search:**
```
http://localhost:5002/api?t=tvsearch&q=Breaking+Bad&season=1&ep=1
```

**Get Capabilities:**
```
http://localhost:5002/api?t=caps
```

## Data Flow

```
Sonarr/Radarr (Torznab Request)
           ↓
   JacRed Torznab Proxy
           ↓
      JacRed API
           ↓
   Return Torrents
           ↓
   Convert to Torznab XML
           ↓
   Return to Sonarr/Radarr
```

## Features Details

### Voice Track Support
The proxy automatically extracts voice track information and the original tracker from torrents and appends them to the title:

```text
Release title | [voice tracks].rus | [tracker: rutracker]
```

Set `APPEND_TRACKER_TO_TITLE=false` to omit the tracker suffix.

### Metadata Extraction
- **Title**: Torrent name with voice tracks and original tracker
- **Size**: Torrent size in bytes
- **Seeders**: Number of seeders
- **Peers**: Number of leechers/peers
- **InfoHash**: Torrent hash for magnet links
- **Category**: Movie (2000) or TV (5000)

### Auto-Cleanup
Query titles are automatically cleaned to remove trailing year information for better search results.

## Logging

The application provides comprehensive logging with:
- **Rotating file handler**: Automatic log rotation at 10MB with 5 backup files
- **Console output**: Real-time logging to stdout
- **Debug information**: Function names and line numbers for easy debugging
- **Request tracking**: All API calls are logged with sanitized parameters (API keys redacted)

View logs:
```bash
# Real-time logs
tail -f /tmp/jacred_proxy.log

# Search logs
grep "\[TORZNAB\]" /tmp/jacred_proxy.log
```

## Troubleshooting

### "Connection refused" errors
- Verify JacRed service is running at the configured `JACRED_BASE_URL`
- Check firewall rules between proxy and JacRed

### "401 Unauthorized" responses
- Ensure `JACRED_APIKEY` environment variable is set correctly
- Verify the API key is valid in JacRed

### No results returned
- Check logs for specific error messages: `grep "\[JACRED\]" /tmp/jacred_proxy.log`
- Verify query parameters are properly formatted
- Test direct JacRed API connection

### High memory usage
- Adjust log rotation settings in the code
- Monitor for connection leaks using: `DEBUG=true LOG_LEVEL=DEBUG python jacred_torznab_proxy.py`

## Error Handling

The proxy gracefully handles:
- Connection timeouts (15 second default)
- Invalid API responses
- Missing or malformed torrent data
- HTTP errors from JacRed
- Network connectivity issues

## Performance Notes

- Request timeout: 15 seconds
- Supports concurrent connections through Flask's built-in threading
- Rotating log files to prevent disk space issues
- Efficient XML generation for large result sets

## Contributing

Contributions are welcome! Please feel free to submit pull requests or open issues for bugs and feature requests.

## License

See LICENSE file for details.

## Support

For issues and questions:
1. Check the troubleshooting section above
2. Review application logs
3. Open an issue on GitHub with relevant log excerpts

---

**Version**: 0.1.0  
**Last Updated**: 2026-05-29
