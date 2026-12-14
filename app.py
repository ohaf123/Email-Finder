import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
from bs4 import BeautifulSoup
from ddgs import DDGS
import streamlit as st

st.set_page_config(page_title="IG Public Email & Source Finder", layout="wide")

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
IGNORED_DOMAINS = {
    "sentry.io", "wixpress.com", "example.com", "domain.com",
    "email.com", "instagram.com", "facebook.com", "twitter.com"
}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/122.0.0.0 Safari/537.36"
}


def clean_handle(raw_value: str) -> str:
    text = str(raw_value).strip()
    text = re.sub(r"^https?://(www\.)?instagram\.com/", "", text, flags=re.I)
    text = text.split("?")[0].strip("/").lstrip("@")
    return text


def extract_valid_emails(text: str) -> list[str]:
    found = EMAIL_REGEX.findall(text or "")
    valid = []
    for email in found:
        email_lower = email.lower()
        domain = email_lower.split("@")[-1]
        if domain not in IGNORED_DOMAINS and not email_lower.endswith((".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp")):
            if email_lower not in valid:
                valid.append(email_lower)
    return valid


def scan_webpage_for_email(url: str) -> list[str]:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=7)
        if resp.status_code != 200:
            return []
        soup = BeautifulSoup(resp.text, "html.parser")
        emails = []

        # Check mailto links first
        for a in soup.find_all("a", href=True):
            if a["href"].lower().startswith("mailto:"):
                addr = a["href"].split(":", 1)[1].split("?")[0].strip()
                emails.extend(extract_valid_emails(addr))

        # Check visible page text
        emails.extend(extract_valid_emails(soup.get_text(" ", strip=True)))
        return list(dict.fromkeys(emails))
    except Exception:
        return []


def research_handle(handle: str, deep_scan_links: bool = True) -> dict:
    clean = clean_handle(handle)
    if not clean:
        return {"Handle": handle, "Email": "", "Source": "Invalid handle"}

    queries = [
        f'"{clean}" instagram email',
        f'"@{clean}" "@gmail.com" OR "@yahoo.com" OR "contact"'
    ]

    candidate_urls = []

    try:
        with DDGS() as ddgs:
            for q in queries:
                results = list(ddgs.text(q, max_results=5))
                for r in results:
                    title = r.get("title", "")
                    body = r.get("body", "")
                    href = r.get("href", "")

                    # 1. Check search snippet directly
                    snippet_emails = extract_valid_emails(f"{title} {body}")
                    if snippet_emails:
                        return {
                            "Handle": clean,
                            "Email": ", ".join(snippet_emails[:2]),
                            "Source": href or "Web Search Snippet"
                        }

                    if href and "instagram.com" not in href.lower() and href not in candidate_urls:
                        candidate_urls.append(href)
                time.sleep(0.4)
    except Exception as e:
        return {"Handle": clean, "Email": "", "Source": f"Search rate-limited: {e}"}

    # 2. Deep-scan top linked websites / Linktrees found in search
    if deep_scan_links:
        for url in candidate_urls[:3]:
            page_emails = scan_webpage_for_email(url)
            if page_emails:
                return {
                    "Handle": clean,
                    "Email": ", ".join(page_emails[:2]),
                    "Source": url
                }

    return {"Handle": clean, "Email": "", "Source": "Not found publicly"}


st.title("Public Instagram Email & Source Research Portal")
st.write("Upload a CSV or Excel sheet containing Instagram handles or profile URLs to find publicly listed emails and their sources.")

uploaded_file = st.file_uploader("Upload CSV or Excel File", type=["csv", "xlsx"])

if uploaded_file:
    df = pd.read_csv(uploaded_file) if uploaded_file.name.endswith(".csv") else pd.read_excel(uploaded_file)
    st.write(f"**Loaded {len(df):,} rows.** Preview:")
    st.dataframe(df.head(5), use_container_width=True)

    col1, col2, col3, col4 = st.columns(4)
    with col1:
        handle_col = st.selectbox("Select Instagram Handle Column", df.columns)
    with col2:
        start_row = st.number_input("Start Row (0-indexed)", min_value=0, max_value=max(0, len(df) - 1), value=0)
    with col3:
        batch_size = st.number_input("Rows to Process in This Batch", min_value=1, max_value=5000, value=min(200, len(df)))
    with col4:
        workers = st.slider("Parallel Workers", min_value=1, max_value=8, value=4)

    deep_scan = st.checkbox("Deep-scan linked websites & Linktrees (slower, finds more emails)", value=True)

    if st.button("Start Deep Research", type="primary"):
        end_row = min(start_row + batch_size, len(df))
        subset = df.iloc[start_row:end_row].copy()
        handles = subset[handle_col].fillna("").tolist()

        results_map = {}
        progress_bar = st.progress(0)
        status_text = st.empty()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_to_idx = {
                executor.submit(research_handle, h, deep_scan): idx
                for idx, h in enumerate(handles)
            }

            completed = 0
            for future in as_completed(future_to_idx):
                idx = future_to_idx[future]
                results_map[idx] = future.result()
                completed += 1
                progress_bar.progress(completed / len(handles))
                status_text.text(f"Processed {completed} / {len(handles)} accounts...")

        ordered_results = [results_map[i] for i in range(len(handles))]
        res_df = pd.DataFrame(ordered_results)

        subset["Found_Email"] = res_df["Email"].values
        subset["Email_Source"] = res_df["Source"].values

        found_count = (subset["Found_Email"] != "").sum()
        st.success(f"Done! Found public emails for {found_count} out of {len(subset)} accounts.")
        st.dataframe(subset, use_container_width=True)

        csv_data = subset.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="Download Enriched CSV",
            data=csv_data,
            file_name=f"enriched_ig_emails_{start_row}_to_{end_row}.csv",
            mime="text/csv"
        )
