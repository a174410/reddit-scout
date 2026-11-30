import requests
sub = "cscareerquestions"
urls = [
    f"https://www.reddit.com/r/{sub}/new.rss?limit=25",
    f"https://www.reddit.com/r/{sub}/new/.rss?limit=25",
]
for u in urls:
    for ua in ["Mozilla/5.0 (compatible; GetAceOfferScout/1.0)", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"]:
        r = requests.get(u, headers={"User-Agent":ua}, timeout=15)
        print(f"=== {r.status_code} {u} | UA={ua[:30]} ===")
        print(r.text[:600])
        print()
