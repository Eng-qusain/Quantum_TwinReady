"""Optional end-to-end check in a REAL browser (Firefox via Selenium). Not part of the pytest suite.

It opens every page of a running Quantum TwinReady, fails on any Streamlit exception box, then runs three workflows
(dashboard snapshot, build a report, save a readiness assessment).

    pip install selenium            # plus Firefox and geckodriver on the PATH (or set FIREFOX_BIN / GECKODRIVER)
    streamlit run app.py --server.port 8599 &
    python tools/browser_walkthrough.py http://localhost:8599

Screenshots go to ./walkthrough_screenshots/. Exit code 1 when any page shows an exception.
"""
import sys, time, json
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8599"
opts = Options(); opts.add_argument("-headless"); opts.binary_location = __import__("os").environ.get("FIREFOX_BIN", "firefox")
drv = webdriver.Firefox(options=opts, service=Service(__import__("os").environ.get("GECKODRIVER", "geckodriver")))
drv.set_window_size(1500, 1000)
wait = WebDriverWait(drv, 60)
import os
os.makedirs("walkthrough_screenshots", exist_ok=True)
results = []

def settle(sec=2.5):
    time.sleep(sec)
    try:
        WebDriverWait(drv, 60).until(lambda d: not d.find_elements(By.CSS_SELECTOR, '[data-testid="stStatusWidget"]'))
    except Exception:
        pass
    time.sleep(0.8)

def exceptions():
    return [e.text[:200] for e in drv.find_elements(By.CSS_SELECTOR, '[data-testid="stException"]')]

def shot(name):
    drv.save_screenshot(f"walkthrough_screenshots/{name}.png")

def click_text(txt, tag="button", timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        for e in drv.find_elements(By.XPATH, f'//{tag}[contains(normalize-space(.), "{txt}")]'):
            if e.is_displayed() and e.is_enabled():
                drv.execute_script("arguments[0].scrollIntoView({block:'center'});", e)
                time.sleep(0.3); e.click(); return True
        time.sleep(0.5)
    return False

drv.get(BASE); settle(6)
links = [(a.text.strip(), a.get_attribute("href")) for a in drv.find_elements(By.CSS_SELECTOR, '[data-testid="stSidebarNavLink"]')]
print("sidebar pages:", len(links), [t for t, _ in links])
for i, (title, href) in enumerate(links if not __import__("os").environ.get("SKIP_PAGES") else [], 1):
    drv.get(href); settle(4)
    ex = exceptions()
    charts = len(drv.find_elements(By.CSS_SELECTOR, ".js-plotly-plot"))
    frames = len(drv.find_elements(By.CSS_SELECTOR, '[data-testid="stDataFrame"]'))
    metrics = len(drv.find_elements(By.CSS_SELECTOR, '[data-testid="stMetric"]'))
    banner = "FICTIONAL" in drv.find_element(By.TAG_NAME, "body").text.upper() or "fictional" in drv.page_source.lower()
    shot(f"{i:02d}_" + __import__("re").sub(r"[^A-Za-z0-9]+", "_", title.splitlines()[-1]).strip("_"))
    results.append({"page": title, "exceptions": ex, "charts": charts, "tables": frames, "metrics": metrics, "fictional_notice": banner})
    print(f"{i:2d} {title:28s} charts={charts} tables={frames} metrics={metrics} exceptions={len(ex)}")
json.dump(results, open("walkthrough_screenshots/pages.json", "w"), indent=1)

# ---- workflow 1: dashboard snapshot adds trend points
drv.get(links[0][1]); settle(5)
before = len(drv.find_elements(By.CSS_SELECTOR, ".js-plotly-plot"))
ok = click_text("Save snapshot"); settle(6)
after = len(drv.find_elements(By.CSS_SELECTOR, ".js-plotly-plot"))
print("snapshot clicked:", ok, "charts before/after:", before, after, "exceptions:", exceptions())
shot("20_dashboard_after_snapshot")

# ---- workflow 2: build and download readiness report
rep = [h for t, h in links if t.endswith("Reports")][0]
drv.get(rep); settle(5)
sel = drv.find_elements(By.CSS_SELECTOR, '[data-testid="stSelectbox"]')[0]
sel.click(); time.sleep(1)
opt = [o for o in drv.find_elements(By.CSS_SELECTOR, '[role="option"]') if "Digital Twin Readiness" in o.text]
opt[0].click(); settle(3)
print("build clicked:", click_text("Build selected report")); settle(12)
dl = [b.text for b in drv.find_elements(By.CSS_SELECTOR, '[data-testid="stDownloadButton"]')]
print("download buttons:", dl, "exceptions:", exceptions())
shot("21_report_built")

# ---- workflow 3: digital twin save assessment
tw = [h for t, h in links if t.endswith("Digital Twin Readiness")][0]
drv.get(tw); settle(5)
for e in drv.find_elements(By.XPATH, '//*[@role="tab"]'):
    if "History and method" in e.text:
        e.click(); break
settle(2)
print("save readiness clicked:", click_text("Save readiness assessment")); settle(6)
body = drv.find_element(By.TAG_NAME, "body").text
print("saved message shown:", "Saved TWN-" in body, "exceptions:", exceptions())
shot("22_twin_saved")
bad = [r for r in results if r["exceptions"]]
print("pages with exceptions:", [r["page"] for r in bad] or "none")
drv.quit()
sys.exit(1 if bad else 0)
