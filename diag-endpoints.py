import requests, time
sub = "cscareerquestions"
UA = "Mozilla/5.0 (compatible; GetAceOfferScout/1.0)"
urls = [
    f"https://rss.reddit.com/r/{sub}/new.rss?limit=25",
    f"https://rss.reddit.com/r/{sub}/new/.rss?limit=25",
    f"https://rss.reddit.com/r/{sub}/.rss?limit=25",
    f"https://www.reddit.com/r/{sub}/new.rss?limit=25&sort=new",
    f"https://feeds.reddit.com/r/{sub}/new.rss?limit=25",
]
for u in urls:
    try:
        r = requests.get(u, headers={"User-Agent":UA}, timeout=15)
        print(f"{r.status_code} len={len(r.content)} {u}")
        print("   ", r.text[:200].replace('\n',' '))
    except Exception as e:
        print(f"ERR {u}: {type(e).__name__}")
    time.sleep(1)
