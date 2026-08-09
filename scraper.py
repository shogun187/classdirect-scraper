import subprocess
import sys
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
import itertools

# =============================
# Configuration
# =============================
# Point this to a directory that already contains multiple pre-copied Firefox profiles.
# Each subfolder should be a standalone profile directory (i.e., contains prefs.js).
POOL_ROOT = Path(r"G:\selenium_profiles_pool")
GECKO_PATH = r"F:\projects\geckodriver.exe"
FIREFOX_BIN = r"C:\Program Files\Mozilla Firefox\firefox.exe"
PAGE_LOAD_STRATEGY = "eager"  # or "normal"

# Path to the post-run script
REMOVE_PARENT_SCRIPT = Path(r"G:\selenium_profiles_pool\removeParent.py")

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
# Utilities for profile pool
# =============================

def discover_profiles(root: Path) -> List[Path]:
    """Return a list of valid, unlocked profile dirs under `root`.
    A valid profile is a directory containing prefs.js and not currently locked.
    """
    if not root.exists():
        raise FileNotFoundError(f"Profile pool root not found: {root}")

    profiles: List[Path] = []
    for p in root.iterdir():
        if not p.is_dir():
            continue
        # Basic sanity check for a FF profile dir
        if not (p / "prefs.js").exists():
            continue
        # Skip profiles that appear locked
        locked_files = {"parent.lock", "lock", ".parentlock"}
        if any((p / lf).exists() for lf in locked_files):
            continue
        profiles.append(p)
    return profiles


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

def process_group(url_group: List[str], profile_dir: Path) -> Tuple[list, list]:
    """Processes a group of URLs using one persistent driver and a dedicated profile.
    Returns (results, failed_urls)
    """
    driver = setup_driver_with_profile(profile_dir)
    group_results, group_failed = [], []
    try:
        for url in url_group:
            try:
                print(f"[{profile_dir.name}] Processing URL: {url}")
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
    return group_results, group_failed


def partition(lst: List[str], n: int) -> List[List[str]]:
    """Round-robin partition of a list into n groups (n >= 1)."""
    return [lst[i::n] for i in range(n)]


def main(input_excel, output_excel, failed_urls_csv, requested_groups=20):
    # Discover available profiles
    profiles = discover_profiles(POOL_ROOT)
    if not profiles:
        raise RuntimeError(f"No valid profiles found under {POOL_ROOT}. Prepare a pool first.")

    # Cap concurrency to available profiles
    num_groups = min(requested_groups, len(profiles))
    print(f"Using {num_groups} parallel drivers (profiles available: {len(profiles)})")

    # Read URLs
    url_df = pd.read_excel(input_excel)
    all_urls = url_df['links'].dropna().astype(str).tolist()

    # Partition URLs
    groups = partition(all_urls, num_groups)

    # Assign one unique profile per group
    assigned_profiles = profiles[:num_groups]

    all_results, all_failed = [], []

    with ThreadPoolExecutor(max_workers=num_groups) as executor:
        futures = [
            executor.submit(process_group, group, prof)
            for group, prof in zip(groups, assigned_profiles)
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


def run_remove_parent(script_path: Path = REMOVE_PARENT_SCRIPT):
    """Run the post-processing script once the main job completes.
    Uses the current Python interpreter. Adjust if the script requires another environment.
    """
    try:
        if not script_path.exists():
            print(f"Post-run script not found: {script_path}")
            return
        print(f"Running post-run script: {script_path}")
        # Use the same interpreter to execute the script
        subprocess.run([sys.executable, str(script_path)], check=True)
        print("Post-run script completed.")
    except subprocess.CalledProcessError as e:
        print(f"Post-run script exited with non-zero status: {e.returncode}")
    except Exception as e:
        print(f"Failed to run post-run script: {e}")


if __name__ == "__main__":
    start = 1
    end = 10
    requested_groups = 30

    for current in range(start, end + 1):
        print(f"current is {current}")
        input_excel = f'./lrv_list/lrv_{current}.xlsx'  # Path to input Excel with URLs (column "links")
        output_excel = f'./lrv_list_output/part{current}_output.xlsx'
        failed_urls_csv = f'./failed_urls/failed_urls_part_{current}.csv'

        # Request up to 20 concurrent drivers; actual number depends on how many profiles are present in POOL_ROOT
        main(input_excel, output_excel, failed_urls_csv, requested_groups=requested_groups)

        run_remove_parent()
