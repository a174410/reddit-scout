import requests, time
sub = "cscareerquestions"
urls = [
    f"https://www.reddit.com/r/{sub}/new/.rss?limit=25",
    f"https://rsshub.app/reddit/r/{sub}/new",
    f"https://rsshub.rssforever.com/reddit/r/{sub}/new",
    f"https://rsshub.app/reddit/r/{sub}",
    f"https://www.reddit.com/r/{sub}/new/.rss?limit=25&raw_json=1",
]
for u in urls:
    try:
        r = requests.get(u, headers={"User-Agent":"Mozilla/5.0 (compatible; GetAceOfferScout/1.0)"}, timeout=15)
        head = r.text[:80].replace('\n',' ')
        print(f"  {r.status_code} len={len(r.content)} {u}")
        print(f"      head: {head}")
    except Exception as e:
        print(f"  ERR {u}: {type(e).__name__}")
    time.sleep(1)
