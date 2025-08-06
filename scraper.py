import logging
import subprocess
import time
import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver import FirefoxProfile
from selenium.webdriver.firefox.service import Service as FirefoxService
from selenium.webdriver.common.by import By
from selenium.webdriver.support.wait import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from concurrent.futures import ThreadPoolExecutor, as_completed
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
import shutil
import tempfile

# Custom exceptions
class ShipNotFound(Exception):
    """Raised when the asset details button is not found."""
    pass


class ShipDetailsFailedToLoad(Exception):
    """Raised when the registry information does not load within the timeout."""
    pass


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


def setup_driver():
    print('Setting up driver')
    try:

        profile_path = r"C:\Users\shaugn\AppData\Roaming\Mozilla\Firefox\Profiles\ucrf1um4.default-release"

        temp_profile = tempfile.mkdtemp(prefix="fx_profile_")
        shutil.copytree(profile_path, temp_profile, dirs_exist_ok=True)

        options = webdriver.FirefoxOptions()
        # options.set_preference("profile", profile_path)

        # profile = FirefoxProfile(profile_path)
        # profile.set_preference("dom.webnotifications.enabled", False)

        options.add_argument("-profile")
        options.add_argument(temp_profile)


        # options.profile = profile_path
        # options.add_argument("--headless")
        options.binary_location = r"C:\Program Files\Mozilla Firefox\firefox.exe"
        options.page_load_strategy = 'eager'
        service = FirefoxService("F:/projects/geckodriver.exe")
        driver = webdriver.Firefox(service=service, options=options)
        print("Active profile dir:", driver.capabilities["moz:profile"])
        print('Driver set up')
        return driver

    except Exception as e:
        print(e)


# def setup_driver():
#     print('Setting up driver')
#     try:
#         chromedriver_path = r"F:/projects/chromedriver.exe"
#         options = Options()
#         profile_path = r"C:\Users\shaugn\AppData\Local\Google\Chrome\User Data"
#         profile_name = "Shaugn"
#         options.add_argument(f"--user-data-dir={profile_path}")
#         options.add_argument(f"--profile-directory={profile_name}")
#         options.add_experimental_option("detach", True)
#
#         service = Service(executable_path=chromedriver_path)
#         driver = webdriver.Chrome(service=service, options=options)
#         return driver
#
#
#     except Exception as e:
#         print(e)

def scrape_vessel_data(url, driver):
    max_retries = 3
    for attempt in range(max_retries):
        driver.get(url)
        # Allow a short wait for any redirect to occur
        time.sleep(2)
        if "b2clogin" in driver.current_url:
            print(f"Attempt {attempt+1}: redirected to login page, retrying...")
        else:
            break
    else:
        # If we exit the loop normally, it means all retries hit the wrong URL.
        raise Exception("Still redirected to login page after retries.")

    # Wait for the "Accept terms and conditions" button
    accept_btn = WebDriverWait(driver, 8).until(
        EC.presence_of_element_located((By.XPATH, "//button[contains(., 'Accept terms and conditions')]"))
    )
    # Scroll down so that the button becomes enabled
    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
    WebDriverWait(driver, 5).until(lambda d: accept_btn.is_enabled())
    accept_btn.click()

    try:
        asset_details_btn = WebDriverWait(driver, 30).until(
            EC.presence_of_element_located((By.XPATH, "//a[contains(., 'Asset details')]"))
        )
        time.sleep(1)  # Pause briefly before clicking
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

    # Parse the page content using BeautifulSoup
    page_content = driver.page_source
    soup = BeautifulSoup(page_content, "html.parser")
    data = {'url': url} | scrape_fields(soup)
    return data



def scrape_fields(soup):
    data = {}
    # Extract the ship name from the designated element
    ship_elem = soup.select_one("md-ink-ripple.asset-name")
    if ship_elem:
        ship_name = ship_elem.get("title", "").strip()
        if ship_name:
            data["Ship Name"] = ship_name

    # Process the detail sections (top and bottom parts)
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


def process_group(url_group):
    """
    Processes a group of URLs using one persistent driver.
    Returns a tuple: (list of scraped results, list of failed URLs)
    """
    driver = setup_driver()
    group_results = []
    group_failed = []
    for url in url_group:
        try:
            print(f"Processing URL: {url}")
            result = scrape_vessel_data(url, driver)
            group_results.append(result)
        except (ShipNotFound, ShipDetailsFailedToLoad):
            group_failed.append(url)
        except Exception as e:
            print(f"Unexpected error for URL {url}: {e}")
            group_failed.append(url)
    driver.quit()
    return group_results, group_failed


def main(input_excel, output_excel, failed_urls_csv, num_groups=10):
    # Read URLs from the Excel file; assumes column name "links"
    url_df = pd.read_excel(input_excel)
    all_urls = url_df['links'].tolist()

    # Partition the URLs into 'num_groups' parts.
    groups = [all_urls[i::num_groups] for i in range(num_groups)]

    all_results = []
    all_failed = []

    # Process each group concurrently with one driver per group
    with ThreadPoolExecutor(max_workers=num_groups) as executor:
        futures = [executor.submit(process_group, group) for group in groups]
        for future in as_completed(futures):
            try:
                group_results, group_failed = future.result()
                all_results.extend(group_results)
                all_failed.extend(group_failed)
            except Exception as e:
                print(f"Error processing a group: {e}")

    # Save the successfully scraped data to an Excel file
    combined_df = pd.DataFrame(all_results)
    combined_df.to_excel(output_excel, index=False)
    print(f"Vessel data has been saved to {output_excel}")

    # Save any URLs that failed to be scraped to a CSV file
    failed_urls_df = pd.DataFrame(all_failed, columns=['failed_url'])
    failed_urls_df.to_csv(failed_urls_csv, index=False)
    print(f"Failed URLs have been saved to {failed_urls_csv}")


if __name__ == "__main__":
    current = 1
    input_excel = f'./lrv_list/lrv_{current}.xlsx'  # Path to input Excel with URLs (column "links")
    output_excel = f'./lrv_list_output/part{current}_output.xlsx'
    failed_urls_csv = f'./failed_urls/failed_urls_part_{current}.csv'
    # Use 10 groups (thus 10 concurrent drivers)
    main(input_excel, output_excel, failed_urls_csv, num_groups=20)