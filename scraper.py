import shutil
import sqlite3
import tempfile
import time
import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.firefox.service import Service as FirefoxService
from selenium.webdriver.common.by import By
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import List, Tuple

# =============================
# Configuration
# =============================
# Your everyday Firefox profile, already logged into classdirect.lr.org.
# We only ever READ its cookies.sqlite (via a copy) — never launch Firefox on it directly.
WORKING_PROFILE = Path(
    r"C:\Users\shaugn\AppData\Roaming\Mozilla\Firefox\Profiles\dgolexc8.default-release-2710549901826"
)
GECKO_PATH = r"F:\projects\geckodriver.exe"
FIREFOX_BIN = r"C:\Program Files\Mozilla Firefox\firefox.exe"
PAGE_LOAD_STRATEGY = "eager"  # or "normal"

# =============================
# Exceptions
# =============================
class ShipNotFound(Exception):
    """Raised when the asset details button is not found."""
    pass


class ShipDetailsFailedToLoad(Exception):
    """Raised when the registry information does not load within the timeout."""
    pass


# =============================
# Auth cookie extraction / lightweight profiles
# =============================

def read_role_cookie(profile: Path) -> Tuple[str, List[str], list]:
    """Read the classdirect.lr.org 'role' session cookie out of a profile's
    cookies.sqlite. Copies the DB first since Firefox may hold a lock on it.
    Returns (create_table_sql, column_names, matching_rows).
    """
    db = profile / "cookies.sqlite"
    if not db.exists():
        raise FileNotFoundError(f"cookies.sqlite not found in {profile}")

    tmp = Path(tempfile.gettempdir()) / f"cd_cookies_{int(time.time() * 1000)}.sqlite"
    shutil.copy2(db, tmp)
    try:
        con = sqlite3.connect(str(tmp))
        schema = con.execute(
            "SELECT sql FROM sqlite_master WHERE name='moz_cookies'"
        ).fetchone()[0]
        cols = [d[1] for d in con.execute("PRAGMA table_info(moz_cookies)").fetchall()]
        rows = con.execute(
            "SELECT * FROM moz_cookies WHERE host='classdirect.lr.org' AND name='role'"
        ).fetchall()
        con.close()
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    if not rows:
        raise RuntimeError(
            f"No 'role' cookie found for classdirect.lr.org in {profile}. "
            "Log into classdirect.lr.org in that profile first."
        )
    return schema, cols, rows


def build_cookie_profile(schema: str, cols: List[str], rows: list) -> Path:
    """Create a throwaway Firefox profile dir containing only the given cookie rows."""
    profile = Path(tempfile.mkdtemp(prefix="cd_cookie_profile_"))
    con = sqlite3.connect(str(profile / "cookies.sqlite"))
    con.execute(schema)
    id_idx = cols.index("id")
    insert_cols = [c for c in cols if c != "id"]
    placeholders = ",".join("?" for _ in insert_cols)
    sql = f"INSERT INTO moz_cookies ({','.join(insert_cols)}) VALUES ({placeholders})"
    for row in rows:
        con.execute(sql, [v for i, v in enumerate(row) if i != id_idx])
    con.commit()
    con.close()
    return profile


# =============================
# Selenium helpers
# =============================

def inject_console_error_listener(driver):
    """Injects a JS snippet that captures console.error messages."""
    script = """
        if (!window._capturedErrors) {
            window._capturedErrors = [];
            var originalConsoleError = console.error;
            console.error = function() {
                window._capturedErrors.push(Array.from(arguments).join(' '));
                originalConsoleError.apply(console, arguments);
            };
            window.onerror = function(message, source, lineno, colno, error) {
                var errorMsg = message + " at " + source + ":" + lineno + ":" + colno;
                window._capturedErrors.push(errorMsg);
            };
        }
    """
    driver.execute_script(script)


def setup_driver_with_profile(profile_dir: Path):
    """Launch Firefox using an existing, pre-copied profile directory."""
    options = webdriver.FirefoxOptions()
    options.binary_location = FIREFOX_BIN
    options.page_load_strategy = PAGE_LOAD_STRATEGY

    # Important for multiple parallel instances
    options.add_argument("-no-remote")
    options.add_argument("-profile")
    options.add_argument(str(profile_dir))

    options.add_argument("-headless")

    service = FirefoxService(GECKO_PATH)
    driver = webdriver.Firefox(service=service, options=options)
    return driver


# =============================
# Scraper core
# =============================

def scrape_vessel_data(url, driver):
    max_retries = 3
    for attempt in range(max_retries):
        driver.get(url)
        time.sleep(2)  # allow a short wait for any redirect
        if "b2clogin" in driver.current_url:
            # transient redirect sometimes happens; retry a few times
            print(f"Attempt {attempt+1}: redirected to login page, retrying...")
        else:
            break
    else:
        raise Exception("Still redirected to login page after retries.")

    # Accept T&C
    accept_btn = WebDriverWait(driver, 10).until(
        EC.presence_of_element_located((By.XPATH, "//button[contains(., 'Accept terms and conditions')]"))
    )
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    WebDriverWait(driver, 5).until(lambda d: accept_btn.is_enabled())
    accept_btn.click()

    try:
        asset_details_btn = WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.XPATH, "//a[contains(., 'Asset details')]"))
        )
        time.sleep(1)
        asset_details_btn.click()
    except Exception:
        print(f"Ship Not Found for URL: {url}")
        raise ShipNotFound()

    try:
        WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.XPATH, "//h3[contains(., 'Registry information')]"))
        )
    except Exception:
        print(f"Ship found but details failed to load for URL: {url}")
        raise ShipDetailsFailedToLoad()

    # Parse
    page_content = driver.page_source
    soup = BeautifulSoup(page_content, "html.parser")
    data = {'url': url} | scrape_fields(soup)
    return data


def scrape_fields(soup):
    data = {}
    ship_elem = soup.select_one("md-ink-ripple.asset-name")
    if ship_elem:
        ship_name = ship_elem.get("title", "").strip()
        if ship_name:
            data["Ship Name"] = ship_name

    detail_sections = soup.find_all("div", class_="detail")
    for section in detail_sections:
        header_elem = section.find("span", class_="label")
        value_elem = section.find("strong")
        if header_elem and value_elem:
            header = header_elem.get_text(strip=True).rstrip(":")
            value = value_elem.get_text(strip=True)
            data[header] = value

        bottom_header = section.find("div", class_="title")
        bottom_value = section.find("div", class_="content")
        if bottom_header and bottom_value:
            header_text = bottom_header.get_text(strip=True)
            value_text = bottom_value.get_text(strip=True)
            if header_text not in ["Asset type", "Flag", "Date of build", "Gross tonnage"]:
                data[header_text] = value_text
        elif bottom_value and not bottom_header:
            if "flex-xs-auto" in bottom_value.get("class", []):
                data["Registered owner"] = bottom_value.get_text(strip=True)

    print('Scraped data:', data)
    return data


# =============================
# Parallel orchestration
# =============================

def process_group(url_group: List[str], worker_id: int, schema: str, cols: List[str], rows: list) -> Tuple[list, list]:
    """Processes a group of URLs using one persistent driver on a throwaway,
    cookie-only profile built from the shared 'role' session cookie.
    Returns (results, failed_urls)
    """
    profile_dir = build_cookie_profile(schema, cols, rows)
    driver = setup_driver_with_profile(profile_dir)
    group_results, group_failed = [], []
    try:
        for url in url_group:
            try:
                print(f"[worker {worker_id}] Processing URL: {url}")
                result = scrape_vessel_data(url, driver)
                group_results.append(result)
            except ShipDetailsFailedToLoad:
                group_failed.append(url)
            except Exception as e:
                print(f"Unexpected error for URL {url}: {e}")
                group_failed.append(url)
    finally:
        try:
            driver.quit()
        except Exception:
            pass
        shutil.rmtree(profile_dir, ignore_errors=True)
    return group_results, group_failed


def partition(lst: List[str], n: int) -> List[List[str]]:
    """Round-robin partition of a list into n groups (n >= 1)."""
    return [lst[i::n] for i in range(n)]


def main(input_excel, output_excel, failed_urls_csv, requested_groups=20):
    # Pull the shared session cookie once; each worker gets its own throwaway
    # profile built from it (no more pre-copied profile pool).
    schema, cols, rows = read_role_cookie(WORKING_PROFILE)

    num_groups = requested_groups
    print(f"Using {num_groups} parallel drivers (shared session cookie)")

    # Read URLs
    url_df = pd.read_excel(input_excel)
    all_urls = url_df['links'].dropna().astype(str).tolist()

    # Partition URLs
    groups = partition(all_urls, num_groups)

    all_results, all_failed = [], []

    with ThreadPoolExecutor(max_workers=num_groups) as executor:
        futures = [
            executor.submit(process_group, group, worker_id, schema, cols, rows)
            for worker_id, group in enumerate(groups)
        ]
        for future in as_completed(futures):
            try:
                group_results, group_failed = future.result()
                all_results.extend(group_results)
                all_failed.extend(group_failed)
            except Exception as e:
                print(f"Error processing a group: {e}")

    # Save outputs
    combined_df = pd.DataFrame(all_results)
    combined_df.to_excel(output_excel, index=False)
    print(f"Vessel data has been saved to {output_excel}")

    failed_urls_df = pd.DataFrame(all_failed, columns=['failed_url'])
    failed_urls_df.to_csv(failed_urls_csv, index=False)
    print(f"Failed URLs have been saved to {failed_urls_csv}")


if __name__ == "__main__":
    start = 1
    end = 1
    requested_groups = 30

    for current in range(start, end + 1):
        print(f"current is {current}")
        input_excel = f'./lrv_list/lrv_{current}.xlsx'  # Path to input Excel with URLs (column "links")
        output_excel = f'./lrv_list_output/part{current}_output.xlsx'
        failed_urls_csv = f'./failed_urls/failed_urls_part_{current}.csv'

        main(input_excel, output_excel, failed_urls_csv, requested_groups=requested_groups)
