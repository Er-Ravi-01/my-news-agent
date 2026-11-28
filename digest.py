"""Daily Hacker News digest: fetch top stories, pick the ones that match your
interests (Gemini if a key is set, keyword match otherwise), email them."""
import html
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

import requests

HN = "https://hacker-news.firebaseio.com/v0"
TOP_N = int(os.getenv("TOP_N", "120"))      # how many top stories to scan
PICKS = int(os.getenv("PICKS", "10"))       # how many to send you
MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")  # change if Google renames it
INTERESTS = os.getenv(
    "INTERESTS",
    "AI, AI agents, LLM, India, semiconductor, nuclear, hydrogen, robotics, "
    "welding, inspection, pressure vessel, boiler, quality engineering",
)


def get_item(item_id):
    try:
        return requests.get(f"{HN}/item/{item_id}.json", timeout=15).json()
    except Exception:
        return None


def fetch_stories():
    ids = requests.get(f"{HN}/topstories.json", timeout=15).json()[:TOP_N]
    with ThreadPoolExecutor(16) as ex:
        items = list(ex.map(get_item, ids))
    stories = []
    for it in items:
        if it and it.get("type") == "story" and it.get("title"):
            hn_link = f"https://news.ycombinator.com/item?id={it['id']}"
            stories.append({
                "id": it["id"],
                "title": it["title"],
                "url": it.get("url") or hn_link,
                "hn": hn_link,
                "points": it.get("score", 0),
                "comments": it.get("descendants", 0),
            })
    return stories


def pick_with_gemini(stories, api_key):
    listing = "\n".join(f"{s['id']} | {s['title']} | {s['points']} pts" for s in stories)
    prompt = (
        f"My interests: {INTERESTS}.\n"
        f"From these Hacker News stories, pick the {PICKS} most relevant and useful to me. "
        'Return a JSON array of objects {"id": number, "why": "one short sentence on why it '
        'matters to me"}, best first.\n\n' + listing
    )
    r = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
        headers={"x-goog-api-key": api_key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"},
        },
        timeout=60,
    )
    r.raise_for_status()
    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    by_id = {s["id"]: s for s in stories}
    picks = [dict(by_id[p["id"]], why=p.get("why", ""))
             for p in json.loads(text) if p.get("id") in by_id]
    return picks[:PICKS]


def pick_with_keywords(stories):
    words = [w.strip() for w in INTERESTS.split(",") if w.strip()]

    def score(s):
        return sum(bool(re.search(rf"\b{re.escape(w)}", s["title"], re.I)) for w in words)

    ranked = sorted(stories, key=lambda s: (score(s), s["points"]), reverse=True)
    return ranked[:PICKS]


def render(picks):
    rows = []
    for p in picks:
        why = f"<br><small>{html.escape(p['why'])}</small>" if p.get("why") else ""
        rows.append(
            f"<li><a href='{html.escape(p['url'])}'>{html.escape(p['title'])}</a> "
            f"({p['points']} pts, <a href='{p['hn']}'>{p['comments']} comments</a>){why}</li>"
        )
    return "<h2>Your Hacker News digest</h2><ol>" + "".join(rows) + "</ol>"


def send_email(body, api_key, to):
    r = requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "from": "onboarding@resend.dev",
            "to": [to],
            "subject": "Your daily Hacker News digest",
            "html": body,
        },
        timeout=30,
    )
    r.raise_for_status()


def main():
    stories = fetch_stories()
    gemini_key = os.getenv("GEMINI_API_KEY")
    picks = None
    if gemini_key:
        try:
            picks = pick_with_gemini(stories, gemini_key)
        except Exception as e:
            print("Gemini failed, using keyword fallback:", e)
    if not picks:
        picks = pick_with_keywords(stories)

    body = render(picks)
    with open("digest.html", "w", encoding="utf-8") as f:
        f.write(body)
    for p in picks:
        print("-", p["title"], p["url"])

    resend_key, to = os.getenv("RESEND_API_KEY"), os.getenv("EMAIL_RECIPIENT")
    if resend_key and to:
        send_email(body, resend_key, to)
        print("Email sent.")
    else:
        print("No email keys set; saved digest.html only.")


if __name__ == "__main__":
    main()
