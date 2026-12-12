# Searchmont History: rebuilt site

A simple, fast rebuild of searchmonthistory.ca that works on a PC, a phone, and the
community-centre touch screen. It is plain HTML/CSS/JavaScript, hosted free on GitHub Pages.

Every topic and section is a real web page with its own address, title and description,
so search engines can find it. Text in newspaper clippings and documents has been read
from the images automatically (OCR) and appears under each one ("Read the text in this
image"), so it can be read, searched on the site, and found by Google.

## What's here

| File / folder | What it is |
|---|---|
| `data/site.json` | **All the content**: topics → sections → stories (caption + photos/films + text read from each image) |
| `build.py`       | Turns `data/site.json` into the web pages. Run it after any content change |
| `index.html`, `townsite/`, `lumber/`, … | The generated pages (don't edit by hand; they're overwritten by `build.py`) |
| `search/`, `search-index.json` | The site search page and its data |
| `sitemap.xml`, `robots.txt` | Help search engines find every page |
| `style.css`, `app.js` | Styling; photo viewer, menu, search and kiosk mode |
| `images/`, `thumbs/`, `video/` | Full-size photos, small versions, and films |

## Changing content

1. Edit `data/site.json`: captions are in `caption`, the text read from an image is in that photo's `text`.
   Correcting OCR mistakes there improves both the page and search results.
2. To add a photo, put it in `images/` and a smaller copy (about 640px) with the same name in `thumbs/`,
   then add `{"src": "name.jpg", "w": width, "h": height}` to a story's `media` list.
3. Run `python build.py`, then commit and push.

## Keeping in step with the Wix site (searchmonthistory.ca)

A GitHub Action (`.github/workflows/sync-from-wix.yml`) checks the Wix site every morning.
When someone adds or changes something there (a new section, photos, captions, posters on the
home page), it opens a pull request called **"Updates from searchmonthistory.ca"** listing what
changed. GitHub emails you about it. **Merge** it to publish the changes; close it to skip them.

- It keeps what was added here: corrected image text, "links" cards and the page addresses.
- New photos are downloaded, kiosk QR codes are swapped for the article they point to, and the
  text in new clippings is read automatically.
- If the Wix site looks broken or empty, it changes nothing.
- Run it any time from the **Actions** tab → "Sync from searchmonthistory.ca" → **Run workflow**,
  or on your own computer with `pip install -r tools/requirements.txt` then `python tools/wix_sync.py`.

One-time setting: **Settings → Actions → General → Workflow permissions** → tick
"Allow GitHub Actions to create and approve pull requests", then **Save**.

## When the domain moves to searchmonthistory.ca

Change `BASE_URL` at the top of `build.py` to `https://searchmonthistory.ca/`, run
`python build.py`, commit and push. Then submit `https://searchmonthistory.ca/sitemap.xml`
in Google Search Console so Google indexes every page quickly.

## Touch screen (kiosk) mode

Open the site with `?kiosk` on the end of the address. After 15 minutes with no touches
it returns to the home page.

## Viewing locally

```bash
python -m http.server 8000
```

Then open http://localhost:8000
