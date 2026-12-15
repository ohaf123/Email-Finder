import re
import time
import random
import threading
from urllib.parse import urlparse, unquote
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
from bs4 import BeautifulSoup
from ddgs import DDGS
import streamlit as st

st.set_page_config(page_title="Deep IG Lead, Email & Social Intelligence", layout="wide")

SEARCH_LOCK = threading.Lock()

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
IGNORED_DOMAINS = {
    "sentry.io", "wixpress.com", "example.com", "domain.com", "email.com",
    "instagram.com", "facebook.com", "twitter.com", "x.com", "tiktok.com",
    "youtube.com", "linkedin.com", "threads.net", "linktr.ee", "google.com",
    "schema.org", "w3.org", "apple.com", "amazon.com", "cloudflare.com"
}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
]

COUNTRY_SIGNALS = {
    "United States": [r"\busa\b", r"\bu\.s\.a?\b", r"\bunited states\b", r"\bnyc\b", r"\blos angeles\b", r"\bmiami\b", r"\btexas\b", r"\bcalifornia\b", r"\bnew york\b", r"\bchicago\b", r"\batlanta\b", r"\bflorida\b", r"\+1[\s\-\(]?\d{3}"],
    "United Kingdom": [r"\buk\b", r"\bu\.k\.\b", r"\bunited kingdom\b", r"\blondon\b", r"\bmanchester\b", r"\bbirmingham\b", r"\bengland\b", r"\bscotland\b", r"\.co\.uk\b", r"\+44"],
    "Canada": [r"\bcanada\b", r"\btoronto\b", r"\bvancouver\b", r"\bmontreal\b", r"\bcalgary\b", r"\bontario\b", r"\.ca\b"],
    "Australia": [r"\baustralia\b", r"\bsydney\b", r"\bmelbourne\b", r"\bbrisbane\b", r"\bperth\b", r"\.com\.au\b", r"\+61"],
    "UAE": [r"\buae\b", r"\bdubai\b", r"\babu dhabi\b", r"\bemirates\b", r"\.ae\b", r"\+971"],
    "India": [r"\bindia\b", r"\bmumbai\b", r"\bdelhi\b", r"\bbangalore\b", r"\bbengaluru\b", r"\bhyderabad\b", r"\.in\b", r"\+91"],
    "Pakistan": [r"\bpakistan\b", r"\bkarachi\b", r"\blahore\b", r"\bislamabad\b", r"\brawalpindi\b", r"\.pk\b", r"\+92"],
    "Germany": [r"\bgermany\b", r"\bberlin\b", r"\bmunich\b", r"\bhamburg\b", r"\bdeutschland\b", r"\.de\b", r"\+49"],
    "France": [r"\bfrance\b", r"\bparis\b", r"\blyon\b", r"\.fr\b", r"\+33"],
    "Spain": [r"\bspain\b", r"\bmadrid\b", r"\bbarcelona\b", r"\bespaña\b", r"\.es\b", r"\+34"],
    "Italy": [r"\bitaly\b", r"\bmilan\b", r"\brome\b", r"\bitalia\b", r"\.it\b", r"\+39"],
    "Brazil": [r"\bbrazil\b", r"\bbrasil\b", r"\bsao paulo\b", r"\brio de janeiro\b", r"\.com\.br\b", r"\+55"],
    "Mexico": [r"\bmexico\b", r"\bméxico\b", r"\bcdmx\b", r"\.com\.mx\b", r"\+52"],
    "Saudi Arabia": [r"\bsaudi\b", r"\briyadh\b", r"\bjeddah\b", r"\bksa\b", r"\.sa\b", r"\+966"],
    "South Africa": [r"\bsouth africa\b", r"\bjohannesburg\b", r"\bcape town\b", r"\.co\.za\b", r"\+27"],
    "Philippines": [r"\bphilippines\b", r"\bmanila\b", r"\.ph\b", r"\+63"],
    "Indonesia": [r"\bindonesia\b", r"\bjakarta\b", r"\bbali\b", r"\.id\b", r"\+62"],
    "Nigeria": [r"\bnigeria\b", r"\blagos\b", r"\babuja\b", r"\.ng\b", r"\+234"],
}


def get_headers():
    return {"User-Agent": random.choice(USER_AGENTS), "Accept-Language": "en-US,en;q=0.9"}


def clean_handle(raw_value: str) -> str:
    text = str(raw_value).strip()
    text = re.sub(r"^https?://(www\.)?instagram\.com/", "", text, flags=re.I)
    text = text.split("?")[0].strip("/").lstrip("@")
    return text


def extract_valid_emails(text: str) -> list:
    if not text:
        return []
    normalized = re.sub(r"\s*[\[\(]?\s*at\s*[\]\)]?\s*", "@", text, flags=re.I)
    normalized = re.sub(r"\s*[\[\(]?\s*dot\s*[\]\)]?\s*", ".", normalized, flags=re.I)
    found = EMAIL_REGEX.findall(normalized)
    valid = []
    for email in found:
        email_lower = email.lower().strip(".,;:!?()[]<>\"'")
        if email_lower.endswith(IMAGE_EXTS):
            continue
        parts = email_lower.split("@")
        if len(parts) != 2:
            continue
        user_part, domain = parts
        if domain in IGNORED_DOMAINS or "." not in domain or len(user_part) < 2:
            continue
        if email_lower not in valid:
            valid.append(email_lower)
    return valid


def detect_country(text: str) -> str:
    if not text:
        return "Unknown"
    low = text.lower()
    scores = {}
    for country, patterns in COUNTRY_SIGNALS.items():
        score = 0
        for pat in patterns:
            if re.search(pat, low):
                score += 1
        if score > 0:
            scores[country] = score
    if not scores:
        return "Unknown"
    return max(scores, key=scores.get)


def classify_url(url: str, socials: dict):
    u = url.lower()
    if "instagram.com" in u:
        return
    elif "facebook.com" in u and not socials["Facebook"]:
        socials["Facebook"] = url
    elif any(k in u for k in ["linktr.ee", "beacons.ai", "stan.store", "hoo.be", "bio.link", "linkin.bio", "taplink"]):
        if not socials["Linktree_Bio"]:
            socials["Linktree_Bio"] = url
    elif "linkedin.com" in u and not socials["LinkedIn"]:
        socials["LinkedIn"] = url
    elif ("youtube.com" in u or "youtu.be" in u) and not socials["YouTube"]:
        socials["YouTube"] = url
    elif "tiktok.com" in u and not socials["TikTok"]:
        socials["TikTok"] = url
    elif ("twitter.com" in u or "x.com" in u) and not socials["X_Twitter"]:
        socials["X_Twitter"] = url
    elif "threads.net" in u and not socials["Threads"]:
        socials["Threads"] = url
    else:
        if not socials["Website"]:
            socials["Website"] = url


def safe_ddgs_search(query: str, max_results: int = 6) -> list:
    for attempt in range(3):
        try:
            with SEARCH_LOCK:
                time.sleep(random.uniform(0.35, 0.75))
                with DDGS() as ddgs:
                    return list(ddgs.text(query, max_results=max_results))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return []


def scrape_page_deep(url: str):
    try:
        resp = requests.get(url, headers=get_headers(), timeout=8, allow_redirects=True)
        if resp.status_code != 200:
            return [], [], ""
        soup = BeautifulSoup(resp.text, "html.parser")
        emails = []
        outbound_links = []

        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                addr = unquote(href.split(":", 1)[1].split("?")[0]).strip()
                emails.extend(extract_valid_emails(addr))
            elif href.startswith("http"):
                outbound_links.append(href)

        visible_text = soup.get_text(" ", strip=True)
        emails.extend(extract_valid_emails(visible_text))
        return list(dict.fromkeys(emails)), list(dict.fromkeys(outbound_links)), visible_text[:4000]
    except Exception:
        return [], [], ""


def scan_linktree_sublinks(out_links: list, socials: dict, collected_text: list):
    skip_domains = ["instagram.com", "facebook.com", "tiktok.com", "youtube.com", "twitter.com", "x.com", "spotify.com", "apple.com"]
    for sub_link in out_links[:3]:
        if any(s in sub_link.lower() for s in skip_domains):
            continue
        sub_emails, _, sub_text = scrape_page_deep(sub_link)
        collected_text.append(sub_text)
        if sub_emails:
            if not socials["Website"]:
                socials["Website"] = sub_link
            return sub_emails, sub_link
    return [], ""


def research_account(handle: str, extra_name: str = "") -> dict:
    clean = clean_handle(handle)
    socials = {
        "Website": "",
        "Linktree_Bio": "",
        "Facebook": "",
        "LinkedIn": "",
        "YouTube": "",
        "TikTok": "",
        "X_Twitter": "",
        "Threads": ""
    }
    if not clean:
        return {
            "Handle": handle,
            "Email": "",
            "Email_Source": "Invalid handle",
            "Country": "Unknown",
            **socials
        }

    found_emails = []
    email_source = ""
    collected_text = []
    urls_to_scan = []

    name_part = f' "{extra_name.strip()}"' if extra_name and str(extra_name).strip() else ""

    q1 = f'"{clean}"{name_part} (instagram OR linktr.ee OR beacons.ai OR email OR "@gmail.com" OR contact)'
    q2 = f'"{clean}"{name_part} (site:facebook.com OR site:linktr.ee OR site:youtube.com OR site:linkedin.com OR site:tiktok.com)'

    results = safe_ddgs_search(q1, max_results=7)
    if len(results) < 4 or not any(extract_valid_emails(r.get("body", "")) for r in results):
        results.extend(safe_ddgs_search(q2, max_results=5))

    for r in results:
        title = r.get("title", "")
        body = r.get("body", "")
        href = r.get("href", "")
        snippet_combo = f"{title} {body} {href}"
        collected_text.append(snippet_combo)

        if href:
            classify_url(href, socials)
            if "instagram.com" not in href.lower() and href not in urls_to_scan:
                urls_to_scan.append(href)

        snippet_emails = extract_valid_emails(snippet_combo)
        if snippet_emails and not found_emails:
            found_emails = snippet_emails
            email_source = href or "Search Snippet"

    prioritized_urls = []
    for key in ["Linktree_Bio", "Website", "YouTube", "Facebook"]:
        if socials[key] and socials[key] not in prioritized_urls:
            prioritized_urls.append(socials[key])

    for u in urls_to_scan:
        if u not in prioritized_urls and not any(bad in u.lower() for bad in ["instagram.com", "tiktok.com", "linkedin.com"]):
            prioritized_urls.append(u)

    for url in prioritized_urls[:4]:
