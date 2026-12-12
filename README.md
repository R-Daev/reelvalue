# ReelValue — Hollywood Box Office in Today's Dollars

A static, zero-cost website that converts classic and modern Hollywood box office collections into 2026 U.S. dollars using official Bureau of Labor Statistics (BLS) CPI-U data (1914–2026).

## Project Structure

```text
reelvalue/
├── index.html                        # Public website (loads data/movies.json automatically)
├── assets/
│   └── hero-theater.png              # Art-deco cinema hero banner
├── data/
│   └── movies.json                   # Pre-loaded starter set (overwritten with 1,000+ TMDB films)
├── scripts/
│   └── fetch_movies.py               # Python TMDB + BLS CPI-U data pipeline
├── .github/workflows/
│   └── update-movies.yml             # Weekly GitHub Action to refresh data/movies.json
├── robots.txt                        # Search engine crawl rules
├── sitemap.xml                       # Sitemap for Google Search Console & Brave
├── requirements.txt                  # Python dependencies
└── .gitignore                        # Keeps local secrets (.env) out of Git
```

## 1. Upload to GitHub

Create a new public repository on GitHub (for example, `reelvalue`), then run inside this folder:

```bash
git init
git add .
git commit -m "Initial ReelValue Hollywood box office tracker"
git branch -M main
git remote add origin https://github.com/YOUR_USERNAME/reelvalue.git
git push -u origin main
```

## 2. Pull 1,000+ Hollywood Movies Automatically (Free TMDB API)

1. Get a free API key at [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api).
2. **Option A — Run via GitHub Actions (Recommended, zero local setup):**
   - In your GitHub repo, go to **Settings → Secrets and variables → Actions → New repository secret**.
   - Name: `TMDB_API_KEY`, Value: your TMDB v3 API key.
   - Go to **Actions → Update Hollywood Box Office Data → Run workflow**.
   - Within ~2 minutes, GitHub Actions will fetch 1,000+ Hollywood movies and commit the updated `data/movies.json` automatically every week.
3. **Option B — Run Locally on Your PC:**
   ```bash
   pip install -r requirements.txt
   set TMDB_API_KEY=your_api_key_here
   python scripts/fetch_movies.py --limit 1000
   git add data/movies.json && git commit -m "Update movie dataset" && git push
   ```

## 3. Publish Live for Google, Brave & Other Search Engines

1. In your GitHub repo, open **Settings → Pages**.
2. Under **Build and deployment**, set Source to **Deploy from a branch**, select `main` and `/ (root)`, and click **Save**.
3. Your site will go live at `https://YOUR_USERNAME.github.io/reelvalue/`.
4. Update the URL inside `sitemap.xml` and `robots.txt` to your live URL, then submit `sitemap.xml` in [Google Search Console](https://search.google.com/search-console). Brave Search indexes live public sites automatically once crawled.
