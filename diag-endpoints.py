import requests, time, json
UA = "Mozilla/5.0 (compatible; GetAceOfferScout/1.0)"
urls = [
    ("pullpush", "https://api.pullpush.io/reddit/search/submission/?subreddit=cscareerquestions&size=5&sort=desc&sort_type=created_utc"),
    ("arcticshift", "https://arctic-shift.photon-reddit.com/api/posts/search?subreddit=cscareerquestions&limit=5&sort=desc"),
    ("oauth-reachability", "https://oauth.reddit.com/r/cscareerquestions/new?limit=5"),
]
for name, u in urls:
    try:
        r = requests.get(u, headers={"User-Agent":UA}, timeout=20)
        print(f"[{name}] {r.status_code} len={len(r.content)}")
        print("   ", r.text[:300].replace('\n',' '))
    except Exception as e:
        print(f"[{name}] ERR {type(e).__name__}: {str(e)[:100]}")
    time.sleep(1)
