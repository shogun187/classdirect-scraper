# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

This is a web scraping project that extracts vessel/ship data from a maritime registry website. The scraper uses Selenium with Firefox to navigate authenticated pages, scrape vessel details, and output structured data to Excel files.

## Architecture

### Core Scraping Flow
The scraper is built around a parallel processing architecture:

1. **Profile Pool System** (`discover_profiles()` in scraper.py:46-65): Uses pre-configured Firefox profiles from an external directory (`POOL_ROOT`) to enable parallel scraping sessions. Each profile is already authenticated, avoiding login requirements.

2. **Parallel Processing** (`process_group()` in scraper.py:195-217): URLs are partitioned into groups using round-robin distribution. Each group is assigned one Firefox profile and processed by a dedicated thread.

3. **Scraping Pipeline** (`scrape_vessel_data()` in scraper.py:113-156):
   - Navigate to vessel URL
   - Handle login redirects (retry mechanism)
   - Accept terms and conditions
   - Click "Asset details" button
   - Wait for "Registry information" section to load
   - Parse HTML with BeautifulSoup

4. **Data Extraction** (`scrape_fields()` in scraper.py:159-188): Extracts ship name and various detail fields from the page HTML using CSS selectors and class-based matching.

5. **Post-Processing**: After all URLs are processed, runs an external cleanup script (`removeParent.py`) to unlock Firefox profiles by removing lock files.

### Data Flow
- **Input**: Excel files in `lrv_list/` directory (e.g., `lrv_1.xlsx`, `lrv_2.xlsx`) containing a 'links' column with vessel URLs
- **Output**: Excel files in `lrv_list_output/` with scraped vessel data
- **Failed URLs**: CSV files in `failed_urls/` tracking URLs that failed to scrape

### Key Configuration (scraper.py:17-27)
- `POOL_ROOT`: Directory containing pre-copied Firefox profiles (external to project)
- `GECKO_PATH`: Path to geckodriver executable
- `FIREFOX_BIN`: Path to Firefox binary
- `PAGE_LOAD_STRATEGY`: Set to "eager" for faster page loading
- `REMOVE_PARENT_SCRIPT`: Path to profile cleanup script (external)

## Running the Scraper

### Prerequisites
The scraper requires:
- Firefox browser installed at the configured path
- geckodriver executable
- Pre-configured Firefox profile pool directory (external to this repo)
- Virtual environment activated

### Activate Virtual Environment
```bash
.venv\Scripts\activate  # Windows
```

### Run Scraper
```bash
python scraper.py
```

The script processes batches defined in the `__main__` block (scraper.py:288-303). Modify the `start` and `end` variables to control which input files to process.

### Combine Output Files
After scraping multiple batches:
```bash
cd lrv_list_output
python excel_combiner.py
```
This combines all `part*_output.xlsx` files into `combined_output.xlsx`.

## Custom Exceptions

- `ShipNotFound`: Raised when "Asset details" button is not found (vessel doesn't exist)
- `ShipDetailsFailedToLoad`: Raised when "Registry information" section fails to load within timeout

## Important Implementation Details

### Concurrency Model
- Uses `ThreadPoolExecutor` with up to 20 workers (or fewer if insufficient profiles available)
- Each worker gets one persistent WebDriver instance with a dedicated profile
- Round-robin URL distribution ensures balanced load across workers
- Thread-safe because each driver operates independently

### Profile Management
- Profiles must be pre-copied and unlocked before running
- Profile lock detection: checks for `parent.lock`, `lock`, `.parentlock` files
- Post-run cleanup via external script unlocks profiles for reuse

### Error Handling Strategy
- Login redirect retries: 3 attempts with 2-second delays
- Failed URLs are logged to CSV rather than stopping execution
- Two failure modes tracked separately: ship not found vs. details load timeout

### Page Load Optimization
- "eager" page load strategy to reduce wait time
- Headless mode (`-headless` flag)
- `-no-remote` flag enables multiple parallel Firefox instances
