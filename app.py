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
IGNORED_DOMAINS = {"sentry.io", "wixpress.com", "example.com", "domain.com", "email.com", "instagram.com", "facebook.com", "twitter.com", "x.com", "tiktok.com", "youtube.com", "linkedin.com", "threads.net", "linktr.ee", "google.com", "schema.org", "w3.org", "apple.com", "amazon.com", "cloudflare.com"}
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico", ".css", ".js")
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/123.0.0.0 Safari/537.36",
]

COUNTRY_SIGNALS = {
    "United States": [r"\busa\b", r"\bu\.s\.a?\b", r"\bunited states\b", r"\bnyc\b", r"\blos angeles\b", r"\bmiami\b", r"\btexas\b", r"\bcalifornia\b", r"\bnew york\b", r"\bchicago\b", r"\batlanta\b", r"\bflorida\b", r"\+1[\s\-\(]?\d{3}"],
    "United Kingdom": [r"\buk\b", r"\bu\.k\.\b", r"\bunited kingdom\b", r"\blondon\b", r"\bmanchester\b", r"\bengland\b", r"\.co\.uk\b", r"\+44"],
    "Canada": [r"\bcanada\b", r"\btoronto\b", r"\bvancouver\b", r"\bmontreal\b", r"\bontario\b", r"\.ca\b"],
    "Australia": [r"\baustralia\b", r"\bsydney\b", r"\bmelbourne\b", r"\bbrisbane\b", r"\.com\.au\b", r"\+61"],
    "UAE": [r"\buae\b", r"\bdubai\b", r"\babu dhabi\b", r"\.ae\b", r"\+971"],
    "India": [r"\bindia\b", r"\bmumbai\b", r"\bdelhi\b", r"\bbangalore\b", r"\bbengaluru\b", r"\.in\b", r"\+91"],
    "Pakistan": [r"\bpakistan\b", r"\bkarachi\b", r"\blahore\b", r"\bislamabad\b", r"\.pk\b", r"\+92"],
    "Germany": [r"\bgermany\b", r"\bberlin\b", r"\bmunich\b", r"\.de\b", r"\+49"],
    "France": [r"\bfrance\b", r"\bparis\b", r"\.fr\b", r"\+33"],
    "Spain": [r"\bspain\b", r"\bmadrid\b", r"\bbarcelona\b", r"\.es\b", r"\+34"],
    "Brazil": [r"\bbrazil\b", r"\bbrasil\b", r"\bsao paulo\b", r"\.com\.br\b", r"\+55"],
    "Saudi Arabia": [r"\bsaudi\b", r"\briyadh\b", r"\bjeddah\b", r"\.sa\b", r"\+966"],
    "South Africa": [r"\bsouth africa\b", r"\bjohannesburg\b", r"\bcape town\b", r"\.co\.za\b", r"\+27"],
    "Nigeria": [r"\bnigeria\b", r"\blagos\b", r"\babuja\b", r"\.ng\b", r"\+234"],
}

def clean_handle(raw_value):
    text = str(raw_value).strip()
    text = re.sub(r"^https?://(www\.)?instagram\.com/", "", text, flags=re.I)
    return text.split("?")[0].strip("/").lstrip("@")

def extract_valid_emails(text):
    if not text:
        return []
    norm = re.sub(r"\s*[\[\(]?\s*at\s*[\]\)]?\s*", "@", text, flags=re.I)
    norm = re.sub(r"\s*[\[\(]?\s*dot\s*[\]\)]?\s*", ".", norm, flags=re.I)
    valid = []
    for email in EMAIL_REGEX.findall(norm):
        el = email.lower().strip(".,;:!?()[]<>\"'")
        if el.endswith(IMAGE_EXTS) or "@" not in el:
            continue
        user_p, dom = el.split("@", 1)
        if dom not in IGNORED_DOMAINS and "." in dom and len(user_p) >= 2 and el not in valid:
            valid.append(el)
    return valid

def detect_country(text):
    if not text:
        return "Unknown"
    low = text.lower()
    scores = {c: sum(1 for p in pats if re.search(p, low)) for c, pats in COUNTRY_SIGNALS.items()}
    scores = {c: s for c, s in scores.items() if s > 0}
    return max(scores, key=scores.get) if scores else "Unknown"

def classify_url(url, socials):
    u = url.lower()
    if "instagram.com" in u:
        return
    elif "facebook.com" in u and not socials["Facebook"]:
        socials["Facebook"] = url
    elif any(k in u for k in ["linktr.ee", "beacons.ai", "stan.store", "hoo.be", "bio.link", "linkin.bio", "taplink"]) and not socials["Linktree_Bio"]:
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
    elif not socials["Website"]:
        socials["Website"] = url

def safe_ddgs_search(query, max_results=6):
    for attempt in range(3):
        try:
            with SEARCH_LOCK:
                time.sleep(random.uniform(0.35, 0.7))
                with DDGS() as ddgs:
                    return list(ddgs.text(query, max_results=max_results))
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    return []

def scrape_page_deep(url):
    try:
        headers = {"User-Agent": random.choice(USER_AGENTS), "Accept-Language": "en-US,en;q=0.9"}
        resp = requests.get(url, headers=headers, timeout=8, allow_redirects=True)
        if resp.status_code != 200:
            return [], [], ""
        soup = BeautifulSoup(resp.text, "html.parser")
        emails, out_links = [], []
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                emails.extend(extract_valid_emails(unquote(href.split(":", 1)[1].split("?")[0]).strip()))
            elif href.startswith("http"):
                out_links.append(href)
        txt = soup.get_text(" ", strip=True)
        emails.extend(extract_valid_emails(txt))
        return list(dict.fromkeys(emails)), list(dict.fromkeys(out_links)), txt[:4000]
    except Exception:
        return [], [], ""


def research_account(handle, extra_name=""):
    clean = clean_handle(handle)
    socials = {"Website": "", "Linktree_Bio": "", "Facebook": "", "LinkedIn": "", "YouTube": "", "TikTok": "", "X_Twitter": "", "Threads": ""}
    if not clean:
        return {"Handle": handle, "Email": "", "Email_Source": "Invalid handle", "Country": "Unknown", **socials}
    found_emails, email_source, collected_text, urls_to_scan = [], "", [], []
    name_part = f' "{extra_name.strip()}"' if extra_name and str(extra_name).strip() else ""
    q1 = f'"{clean}"{name_part} (instagram OR linktr.ee OR beacons.ai OR email OR "@gmail.com" OR contact)'
    q2 = f'"{clean}"{name_part} (site:facebook.com OR site:linktr.ee OR site:youtube.com OR site:linkedin.com OR site:tiktok.com)'
    results = safe_ddgs_search(q1, 7)
    if len(results) < 4 or not any(extract_valid_emails(r.get("body", "")) for r in results):
        results.extend(safe_ddgs_search(q2, 5))
    for r in results:
        combo = f"{r.get('title', '')} {r.get('body', '')} {r.get('href', '')}"
        href = r.get("href", "")
        collected_text.append(combo)
        if href:
            classify_url(href, socials)
            if "instagram.com" not in href.lower() and href not in urls_to_scan:
                urls_to_scan.append(href)
        snip_emails = extract_valid_emails(combo)
        if snip_emails and not found_emails:
            found_emails, email_source = snip_emails, (href or "Search Snippet")
    prio = [socials[k] for k in ["Linktree_Bio", "Website", "YouTube", "Facebook"] if socials[k]]
    for u in urls_to_scan:
        if u not in prio and not any(b in u.lower() for b in ["instagram.com", "tiktok.com", "linkedin.com"]):
            prio.append(u)
    skip_sub = ["instagram.com", "facebook.com", "tiktok.com", "youtube.com", "twitter.com", "x.com", "spotify.com", "apple.com"]
    for url in prio[:4]:
        p_emails, out_links, p_text = scrape_page_deep(url)
        collected_text.append(p_text)
        for link in out_links:
            classify_url(link, socials)
        if p_emails and not found_emails:
            found_emails, email_source = p_emails, url
        if any(b in url.lower() for b in ["linktr.ee", "beacons.ai", "stan.store"]) and not found_emails:
            for sub in out_links[:3]:
                if not any(s in sub.lower() for s in skip_sub):
                    s_emails, _, s_text = scrape_page_deep(sub)
                    collected_text.append(s_text)
                    if s_emails:
                        found_emails, email_source = s_emails, sub
                        socials["Website"] = socials["Website"] or sub
                        break
        if not found_emails and url == socials["Website"]:
            parsed = urlparse(url)
            if parsed.scheme and parsed.netloc:
                c_url = f"{parsed.scheme}://{parsed.netloc}/contact"
                c_emails, _, c_text = scrape_page_deep(c_url)
                collected_text.append(c_text)
                if c_emails:
                    found_emails, email_source = c_emails, c_url
    return {"Handle": clean, "Email": ", ".join(found_emails[:3]), "Email_Source": email_source if found_emails else "Not found publicly", "Country": detect_country(" ".join(collected_text)), **socials}

st.title("Deep IG Lead, Email, Social & Country Research Portal")
uploaded_file = st.file_uploader("Upload CSV or Excel File", type=["csv", "xlsx"])
if uploaded_file:
    df = pd.read_csv(uploaded_file) if uploaded_file.name.endswith(".csv") else pd.read_excel(uploaded_file)
    c1, c2, c3, c4 = st.columns(4)
    handle_col = c1.selectbox("Instagram Handle Column *", df.columns)
    name_col = c2.selectbox("Full / Business Name Column (Optional)", ["(None)"] + list(df.columns))
    start_row = c3.number_input("Start Row (0-indexed)", 0, max(0, len(df) - 1), 0)
    batch_size = c4.number_input("Batch Size", 1, 5000, min(100, len(df)))
    workers = st.slider("Parallel Website Deep-Scan Workers", 2, 12, 8)
    run_btn = st.button("Start Deep Multi-Platform Research", type="primary")
    st.write(f"**Loaded {len(df):,} rows.** Preview:")
    st.dataframe(df.head(5), use_container_width=True)
    if run_btn:
        end_row = min(start_row + batch_size, len(df))
        subset = df.iloc[start_row:end_row].copy()
        handles = subset[handle_col].fillna("").tolist()
        names = subset[name_col].fillna("").tolist() if name_col != "(None)" else [""] * len(handles)
        results_map, prog, status, t0 = {}, st.progress(0), st.empty(), time.time()
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(research_account, h, n): i for i, (h, n) in enumerate(zip(handles, names))}
            for done, fut in enumerate(as_completed(futs), 1):
                results_map[futs[fut]] = fut.result()
                prog.progress(done / len(handles))
                status.text(f"Processed {done} / {len(handles)} accounts ({time.time() - t0:.1f}s)...")
        res_df = pd.DataFrame([results_map[i] for i in range(len(handles))])
        for col in ["Email", "Email_Source", "Country", "Website", "Linktree_Bio", "Facebook", "LinkedIn", "YouTube", "TikTok", "X_Twitter", "Threads"]:
            subset[col] = res_df[col].values
        st.success(f"Done! Found emails for **{(subset['Email'] != '').sum()} / {len(subset)}** accounts.")
        display_df = subset[subset["Email"] != ""] if st.checkbox("Show only rows where an Email was found") else subset
        st.dataframe(display_df, use_container_width=True)
        d1, d2 = st.columns(2)
        d1.download_button("Download Full Enriched CSV", subset.to_csv(index=False).encode("utf-8"), f"enriched_full_{start_row}_to_{end_row}.csv", "text/csv")
        emails_df = subset[subset["Email"] != ""]
        d2.download_button(f"Download Emails-Only CSV ({len(emails_df)} leads)", emails_df.to_csv(index=False).encode("utf-8"), f"emails_only_{start_row}_to_{end_row}.csv", "text/csv")
